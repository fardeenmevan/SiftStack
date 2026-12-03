"""Registered disabled; see the spec in states/il/__init__.py for the reason."""


def fetch(ctx):
    raise NotImplementedError("this source is disabled: see its blocked_reason")


def parse(docs, ctx):
    raise NotImplementedError("this source is disabled: see its blocked_reason")
