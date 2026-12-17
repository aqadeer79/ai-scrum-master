"""Prompt library: versioned templates in files, never strings assembled in code (§3.5).

Each `templates/<name>/v<N>.yaml` declares its variables. A variable is either `trusted` or
the name of the `untrusted_*` tag that its value is wrapped in.
"""

from .library import Prompt, PromptError, load_prompt

__all__ = ["Prompt", "PromptError", "load_prompt"]
