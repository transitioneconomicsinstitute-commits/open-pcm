"""Plain-language help for run failures, shared by the GUI and the command line."""

GENERIC = 'The run stopped before it finished. Check the case inputs with Check case, then try a shorter hour range. The technical detail below may help when asking for support.'

# (test on lower-case message, exception types or None, message). First match wins.
_RULES = (
    (lambda m, e: 'infeasible' in m,
     'No dispatch meets demand. Check generator capacity and line limits, or allow unserved energy.'),
    (lambda m, e: 'unbounded' in m,
     'The model has no limit on some quantity. Check for missing costs or limits on generators, storage or lines.'),
    (lambda m, e: isinstance(e, FileNotFoundError) or 'no such file' in m or 'not found' in m,
     'A file or folder the run needs was not found. Check that the case folder exists and that every file named in case.json is present.'),
    (lambda m, e: isinstance(e, MemoryError) or 'memory' in m,
     'The computer ran out of memory. Try a shorter hour range or smaller blocks.'),
    (lambda m, e: any(w in m for w in ('solver', 'highs', 'linprog', 'time limit', 'numerical')),
     'The solver could not finish. Try a shorter hour range or smaller blocks, and check for very large or very small values in costs and limits.'),
    (lambda m, e: type(e).__name__ == 'CaseError' or 'case.json' in m,
     'The case inputs have a problem. Fix the item named in the message, then run again.'),
    (lambda m, e: 'hour' in m and ('range' in m or 'out of' in m),
     'The chosen hours do not fit the case data. Pick a start and end inside the data and run again.'),
)

def explain_error(exc_or_msg):
    """Return dict(help, detail): a plain-language cause and next step, plus the raw text."""
    e = exc_or_msg if isinstance(exc_or_msg, BaseException) else None
    detail = str(exc_or_msg).strip() or (type(e).__name__ if e else '')
    low = detail.lower()
    for test, text in _RULES:
        if test(low, e): return dict(help=text, detail=detail)
    return dict(help=GENERIC, detail=detail)
