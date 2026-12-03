"""E5 policy selected on the original synthetic tuning set."""

from .hybrid_search import EvidenceSearchPolicy


INITIAL_E5_POLICY = EvidenceSearchPolicy("rrf", 0.82, lexical_only_minimum=None, vector_weight=1.0)
