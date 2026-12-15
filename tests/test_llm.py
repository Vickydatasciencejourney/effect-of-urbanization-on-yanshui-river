"""Tests for analyst_agent.llm.

These tests use "mocks": fake stand-ins for the real Ollama client.
That means they run instantly, need no running Ollama server, and never
call the real model.
"""

from unittest.mock import MagicMock, patch

import ollama
import pytest

from analyst_agent import llm
from analyst_agent.llm import LLMError, ask_model


def make_response(text):
    """Build a fake Ollama reply whose text is `text`."""
    response = MagicMock()
    response.message.content = text  # the same place the real reply keeps its text
    return response


@pytest.fixture
def mock_client_class():
    """Replace ollama.Client with a fake for the length of one test.

    By default the fake model answers "Hello!". Tests can change that.
    """
    with patch("analyst_agent.llm.ollama.Client") as client_class:
        client_class.return_value.chat.return_value = make_response("Hello!")
        yield client_class


# --- The happy path -------------------------------------------------------

def test_returns_the_models_answer(mock_client_class):
    # The model "replies" with extra spaces and a newline around the text.
    mock_client_class.return_value.chat.return_value = make_response("  Hi there.\n")

    assert ask_model("Say hi") == "Hi there."  # spaces are stripped


def test_sends_the_right_request_to_ollama(mock_client_class):
    ask_model("How many rows?")

    # The client must be created for the local server with our timeout...
    mock_client_class.assert_called_once_with(
        host=llm.OLLAMA_HOST, timeout=llm.TIMEOUT_SECONDS
    )
    # ...and asked the right model the user's exact question, thinking off.
    mock_client_class.return_value.chat.assert_called_once_with(
        model="qwen3.5:4b",
        messages=[{"role": "user", "content": "How many rows?"}],
        think=False,
    )


# --- Bad input ------------------------------------------------------------

@pytest.mark.parametrize("bad_question", ["", "   ", "\n\t"])
def test_empty_question_is_rejected_before_contacting_ollama(
    mock_client_class, bad_question
):
    with pytest.raises(ValueError):
        ask_model(bad_question)

    # We should not even have tried to connect.
    mock_client_class.assert_not_called()


# --- Things going wrong ---------------------------------------------------

def test_ollama_not_running_gives_clear_error(mock_client_class):
    mock_client_class.return_value.chat.side_effect = ConnectionError("refused")

    with pytest.raises(LLMError, match="Cannot reach Ollama"):
        ask_model("Hello?")


def test_missing_model_tells_user_how_to_download_it(mock_client_class):
    mock_client_class.return_value.chat.side_effect = ollama.ResponseError(
        "model not found", 404
    )

    with pytest.raises(LLMError, match="ollama pull qwen3.5:4b"):
        ask_model("Hello?")


def test_other_ollama_errors_are_wrapped(mock_client_class):
    mock_client_class.return_value.chat.side_effect = ollama.ResponseError(
        "something broke", 500
    )

    with pytest.raises(LLMError, match="Ollama returned an error"):
        ask_model("Hello?")


def test_unexpected_errors_are_wrapped(mock_client_class):
    mock_client_class.return_value.chat.side_effect = TimeoutError("too slow")

    with pytest.raises(LLMError, match="Unexpected problem"):
        ask_model("Hello?")


@pytest.mark.parametrize("empty_text", ["", "   ", None])
def test_empty_model_answer_is_an_error(mock_client_class, empty_text):
    mock_client_class.return_value.chat.return_value = make_response(empty_text)

    with pytest.raises(LLMError, match="empty answer"):
        ask_model("Hello?")


# --- Safety guard ---------------------------------------------------------

def test_host_is_local_only():
    # Guards our rule "never use a cloud API": the address must be this computer.
    assert llm.OLLAMA_HOST.startswith("http://localhost")
