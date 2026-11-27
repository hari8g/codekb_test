"""RIAF: from a developer's request to a context pack a coding agent can act on.

The pipeline, in the order data flows:

    request
      -> intent.route()        split into task units; score each as a probability
                               distribution over intents; measure ambiguity;
                               pick a branch (single, blended, probe, clarify)
      -> policies.compose()    blend the retrieval policies of the likely intents
                               into one budget split across kinds of evidence
      -> compiler.compile()    find anchors, gather candidate evidence from the
                               index (source, descriptions, call edges with
                               confidence, tests, overviews, history), fill the
                               token budget, stamp every item with where it
                               came from
      -> render.markdown()     the prompt handed to the agent
      -> runner.start()        optional: Claude Code works on an isolated branch

It reuses what the rest of the app has already built: the component catalogue
and call graph, the stored descriptions and vector search, and the calibrated
layer's edge confidences, relevance and match confidence. Every routing and
packing decision is written to the same decision log.
"""

INTENTS = ("bug_fix", "feature", "refactor", "explain", "test", "config", "review", "other")
