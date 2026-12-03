
import os

# Follow-up suggestions are an extra background LLM call; only their own tests turn them on.
os.environ.setdefault("DOCFLOW_FOLLOWUP_QUESTIONS", "0")
