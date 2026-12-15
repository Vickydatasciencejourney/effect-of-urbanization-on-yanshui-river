"""Talk to the local Ollama model.

This module is the only place that communicates with the language model.
Everything stays on your own computer: the address below is localhost,
so no question or data is sent to any cloud service.
"""

import ollama

# The model we use. It must already be downloaded (check with `ollama list`).
MODEL_NAME = "qwen3.5:4b"

# Where the Ollama server runs. "localhost" means "this computer only".
# We set it explicitly so a stray OLLAMA_HOST environment variable
# can never silently redirect our questions to another machine.
OLLAMA_HOST = "http://localhost:11434"

# How many seconds to wait for an answer before giving up.
# A 4B model on a laptop can be slow, so we allow plenty of time.
TIMEOUT_SECONDS = 120


class LLMError(Exception):
    """Raised when we cannot get an answer from the local model.

    Using our own error type lets the rest of the project catch one
    clear exception instead of many different library errors.
    """


def ask_model(question: str) -> str:
    """Send one question to the local model and return its answer as text.

    Args:
        question: What the user wants to ask.

    Returns:
        The model's reply as a plain string.

    Raises:
        ValueError: if the question is empty.
        LLMError: if Ollama is not running, the model is missing,
            or the model returns an error or an empty answer.
    """
    # Reject empty questions early, before wasting time contacting the model.
    if not question or not question.strip():
        raise ValueError("The question must not be empty.")

    try:
        # A Client object remembers the address and the timeout.
        client = ollama.Client(host=OLLAMA_HOST, timeout=TIMEOUT_SECONDS)

        response = client.chat(
            model=MODEL_NAME,
            # Ollama expects a list of messages; "user" marks our own message.
            messages=[{"role": "user", "content": question}],
            # Qwen 3.5 "thinks" out loud by default, which is slow and
            # clutters the answer. We switch that off for now.
            think=False,
        )

    except ConnectionError as error:
        # Raised when nothing is listening at the address: Ollama is off.
        raise LLMError(
            f"Cannot reach Ollama at {OLLAMA_HOST}. "
            "Is it running? Try starting the Ollama app, or run `ollama serve`."
        ) from error

    except ollama.ResponseError as error:
        # Raised when Ollama is running but reports a problem.
        if error.status_code == 404:
            raise LLMError(
                f"Model '{MODEL_NAME}' was not found. "
                f"Download it with: ollama pull {MODEL_NAME}"
            ) from error
        raise LLMError(f"Ollama returned an error: {error}") from error

    except Exception as error:
        # Safety net for anything unexpected (for example, a timeout).
        raise LLMError(f"Unexpected problem talking to Ollama: {error}") from error

    # The reply text lives at response.message.content.
    answer = response.message.content
    if not answer or not answer.strip():
        raise LLMError("The model returned an empty answer.")

    return answer.strip()
