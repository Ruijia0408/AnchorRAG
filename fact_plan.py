"""One snapshot boundary shared by standalone review and final summary checks."""


def verify(plan_id, body, start, amount, mode, *, all_batches, plans, evidence, reviewer):
    plan = plans.load(plan_id)
    if plans.fingerprint(plan['target']) != plan['snapshot']:
        raise ValueError('资料变化，请重新规划')
    invalid = plans.invalid_references(plan, body)
    if invalid:
        return dict(blocked=True, invalid_references=invalid)
    # Exhaust the reader before starting inference so its SQLite context has closed.
    sources = list(evidence.collect(plan))
    result = reviewer(body, sources, plan['snapshot'], start, amount, mode,
                      all_batches=all_batches, read_picture=evidence.picture)
    if plans.fingerprint(plan['target']) != plan['snapshot']:
        raise ValueError('核对期间资料变化，请重新规划')
    return dict(plan_id=plan_id, blocked=bool(result['review'] or result['next_start']), **result)
