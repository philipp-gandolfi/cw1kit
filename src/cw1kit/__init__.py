"""Conformance kit for the Kinward Freight requirements R1 to R8 (Annex D).

The kit checks a CargoWise implementation from the outside: it validates events, computes
the reference touchless measure, compares native results with it, checks schema changes,
measures event delivery and evaluates AI intake. It does not rebuild CargoWise and it holds
no query against CargoWise internals.
"""

__version__ = "0.3.0"
