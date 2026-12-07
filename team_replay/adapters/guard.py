"""Guard every external Replay operation with the database's current owner."""
from __future__ import annotations

import threading


class GuardedFactory:
    def __init__(self, factory, task, services, slot=None, owner=""):
        self.factory, self.task, self.services = factory, task, services
        self.slot, self.owner = slot, owner
        self.revision = getattr(factory, "revision", "")
        self.sessions = []
        self.lock = threading.Lock()

    def guard(self):
        async def check(conn):
            await self.services.tasks.require_current(conn, self.task)
            if self.slot:
                row = await conn.fetchval(
                    f"SELECT 1 FROM {self.services.tx.pool.schema}.resource_leases "
                    "WHERE resource_key=$1 AND owner_id=$2 AND fence=$3 AND lease_until>clock_timestamp()",
                    self.slot[0], self.owner, self.slot[1],
                )
                if row is None:
                    raise RuntimeError("Replay resource lease lost")
        self.services.tx.run_tenant_tx(self.task.tenant_id, check)

    def open(self, context):
        self.guard()
        session = self.factory.open(context)
        with self.lock:
            if any(session is prior for prior in self.sessions):
                raise RuntimeError("Replay factory reused a Session across branches")
            self.sessions.append(session)
        return GuardedSession(session, self.guard)


class GuardedSession:
    def __init__(self, session, guard):
        self.session, self.guard = session, guard
        setter = getattr(session, "set_execution_guard", None)
        if setter:
            setter(guard)

    def send(self, message):
        self.guard()
        return self.session.send(message)

    def prepare_detached(self):
        self.guard()
        return self.session.prepare_detached()

    def restore_detached(self, state, turn):
        self.session.restore_detached(state, turn)

    def submit_detached(self, message):
        self.guard()
        return self.session.submit_detached(message)

    def poll_detached(self, accepted_ids):
        self.guard()
        return self.session.poll_detached(accepted_ids)

    def original_artifacts(self, baseline):
        self.guard()
        return self.session.original_artifacts(baseline)

    def close_detached(self):
        self.guard()
        self.session.close_detached()

    def close(self):
        self.session.close()

    def diagnostics(self):
        callback = getattr(self.session, "diagnostics", None)
        return callback() if callback else {}

    def exclude_assessment_time(self, seconds):
        callback = getattr(self.session, "exclude_assessment_time", None)
        if callback:
            callback(seconds)
