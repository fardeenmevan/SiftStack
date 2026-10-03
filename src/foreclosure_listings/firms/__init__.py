"""Adapters for publishers that serve more than one state from one site.

Brock & Scott, ServiceLink and LOGS Legal publish every state they cover from
the same page layout or API, changing only a state parameter. Their logic
lives here once, bound to a state's ``SourceSpec`` and county list, and each
state pack's ``sources/<key>.py`` is a thin module that builds one and exposes
``fetch``/``parse``. A fix to one of these firms therefore lands in every
state at the same time, rather than in whichever copy someone remembered.
"""
