
import os

# Follow-up suggestions are an extra background LLM call; only their own tests turn them on.
os.environ.setdefault("DOCFLOW_FOLLOWUP_QUESTIONS", "0")

# Most tests exercise the app itself; tests/test_security.py turns sign-in on.
os.environ.setdefault("DOCFLOW_AUTH", "off")
