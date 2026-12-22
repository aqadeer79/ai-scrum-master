"""Quality checks that need models or take minutes, run by hand or in CI (§9).

RAGAS and DeepEval report usage to their makers unless told not to. Nothing about a run leaves
this machine, so both are switched off here, before either is imported.
"""

import os

os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")
os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "1")
