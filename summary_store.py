"""Shared plan snapshots, schema and reference boundaries for reading and verification."""
from course_store import plan_schema as _schema, load_plan

import library3 as lib
import page_reader
import summary_validation as validation


def _snapshot(target):
    documents = lib.pick(target)
    media = lib.course5.files(target)
    return documents, media, [[str(p.relative_to(lib.docs)), lib.key(p)] for p in documents + media]


def load(plan_id):
    return load_plan(lib.db, plan_id)


def _references(plan, body, units):
    first, last = plan['start_page'], plan['end_page']
    spans = []
    if last and body.strip():
        if len(plan['snapshot']) - plan['media_files'] == 1:
            spans.append((plan['snapshot'][0][0], first, last, 0))
        else:
            offset = 0
            paths = (page_reader.targets_for((lib.docs / plan['target']).resolve())
                     if units is None else lib.pick(plan['target']))
            for path in paths:
                size = lib.length(path)
                spans.append((str(path.relative_to(lib.docs)), 1, size, offset))
                offset += size
    def unit_matches(name, a, b):
        with lib.db() as c:
            paths = c.execute('select distinct name from unit where j=? and n between ? and ?',
                              (plan['job'], a, b)).fetchall()
        return len(paths) == 1 and validation._matches(paths[0][0], name)

    return validation.references(body, spans, first, last, units, unit_matches)


def fingerprint(target):
    return _snapshot(target)[2]


def invalid_references(plan, body):
    units = None if plan['mode'] == 'lite' else lib.full_status(plan['job'])['total']
    return _references(plan, body, units)[1]
