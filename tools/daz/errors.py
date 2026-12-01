class DazUserMessage(Exception):
    """A tool failure whose message is shown to the user as the answer, without asking the LLM again.

    For cases the model cannot fix by retrying (e.g. no person in the image), where a small model
    otherwise retries the same call or answers with its own reasoning.
    """
