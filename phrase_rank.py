"""Preserve specific literal evidence across both retrieval pipelines."""
import re
import unicodedata

_SUB = str.maketrans('₀₁₂₃₄₅₆₇₈₉', '0123456789')


def compact(s):
    # Don't collapse superscripts, signs, or the case of chemical elements.
    return ''.join(unicodedata.normalize('NFC', s).translate(_SUB).split())


def literal_indices(query, rows):
    needle = compact(query)
    if len(needle) < 6 or not any(c.isalpha() for c in needle):
        return set()
    # An excerpt can end inside a word, but not inside a longer number.
    pattern = re.escape(needle)
    if needle[0].isdecimal():
        pattern = r'(?<!\d)' + pattern
    if needle[-1].isdecimal():
        pattern += r'(?!\d)'
    match = re.compile(pattern).search
    return {i for i, row in enumerate(rows) if match(compact(row[1]))}


def include(order, pool, exact, budget=4):
    if not exact:
        return pool
    extra = [i for i in order if i in exact][:budget]
    return list(dict.fromkeys([*pool, *extra]))


def locations(conn, rows, exact, kind, docs, key, cap=32):
    """Report ambiguous phrase locations separately from ranked passages."""
    if not exact:
        return []
    table = 'origin' if kind == 'origin' else 'branch join source_page using(uid)'
    found = []
    seen = set()
    from pathlib import Path
    for i in sorted(exact):
        for path, page, h in conn.execute(
            f'select path,page,h from {table} where id=? and in_scope(path) order by path,page',
            (rows[i][0],),
        ):
            if (path,page) in seen:
                continue
            p = Path(path)
            try:
                if not p.resolve().is_relative_to(docs.resolve()) or key(p) != h:
                    continue
            except OSError:
                continue
            seen.add((path,page))
            found.append(dict(file=str(p.relative_to(docs)),page=page,kind=kind))
            if len(found) >= cap:
                return found
    return found


def prioritize(ranked, exact):
    # Stable ordering within the literal and semantic tiers.
    return sorted(ranked, key=lambda i: i not in exact)
