"""What the records of a run still point to has to stay among the entries."""

from operator_agent.core.store import Store
from operator_agent.registry.loader import Registry, RegistryError


def _used(store: Store, table: str, *columns: str) -> list:
    """The table and columns are ours, never input."""
    given = " AND ".join(f"{c} IS NOT NULL" for c in columns)
    sql = f"SELECT DISTINCT {', '.join(columns)} FROM {table} WHERE run=? AND {given}"
    return store.db.execute(sql, (store.run,)).fetchall()


def gone(store: Store, reg: Registry) -> list[str]:
    found = [f"effect {r[0]}" for r in _used(store, "outbox", "effect") if r[0] not in reg.effects]
    found += [f"product {r[0]}" for r in _used(store, "cases", "product") if r[0] not in reg.known]
    found += [f"job {r[0]}" for r in _used(store, "cases", "job") if r[0] not in reg.jobs]
    for what, column, kept in (("stage", "stage", "stages"), ("end state", "end_state", "end_states")):
        for job, name in _used(store, "cases", "job", column):
            if job in reg.jobs and name not in {x.id for x in getattr(reg.jobs[job], kept)}:
                found.append(f"{what} {name} of job {job}")
    return [f"{what} is gone, but this run has used it; put it back" for what in found]


def keep_used(store: Store, reg: Registry) -> Registry:
    if reasons := gone(store, reg):
        raise RegistryError(reasons)
    return reg
