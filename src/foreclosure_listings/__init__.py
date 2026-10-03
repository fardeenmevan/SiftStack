"""Multi-state foreclosure sale listing pipeline.

Pulls foreclosure sale listings from law firm sites, auction marketplaces and
state public notice portals, and emits one CSV per source plus a deduped
skip-trace CSV of listings never seen before.

The core here knows nothing about any particular state. Every state-specific
fact -- which firms publish there, what the counties are called, how that
state's public notice portal behaves -- lives in ``states/<st>/``. Adding a
state is adding a folder, not forking a pipeline. This is not speculative
generality: all eight Alabama sources are already state-parameterized at the
source (Foreclosure Hotline's own dropdown offers AL/GA/IL/MS/TX, Brock &
Scott takes ``_sft_foreclosure_state=al``, Halliday serves ``/live/AL/``), so
hardcoding Alabama would have thrown away work the sites already did.

Run it manually:

    python src/foreclosure_listings/run.py --doctor
    python src/foreclosure_listings/run.py --state AL
"""

__all__ = ["__version__"]

__version__ = "0.1.0"
