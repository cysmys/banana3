"""Single-instance, read-only operational snapshots. No session or task payloads leave the server."""
from collections import Counter, deque
import os
from pathlib import Path
import shutil
import threading
import time

from fastapi import APIRouter, Depends, Request

from webapp.backend.auth_routes import admin_session
from webapp.backend.generation_settings import TaskLimits

router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin_session)])


def linux_totals(proc=Path("/proc")):
    # Guest time is already included in user/nice. Treat iowait as non-busy.
    fields = list(map(int, (proc / "stat").read_text().splitlines()[0].split()[1:9]))
    mem = {line.split()[0]: int(line.split()[1]) * 1024 for line in (proc / "meminfo").read_text().splitlines()
           if line.startswith(("MemTotal:", "MemAvailable:"))}
    return sum(fields), fields[3] + fields[4], mem["MemTotal:"], mem["MemAvailable:"]


def system_totals():
    """CPU cumulative total/idle plus physical memory total/available in bytes."""
    if os.name == "nt":
        import ctypes as c
        idle, kernel, user = (c.c_ulonglong() for _ in range(3))
        win = c.windll.kernel32
        # MEMORYSTATUSEX starts with two DWORDs and seven DWORDLONGs.
        memory = (c.c_ulonglong * 8)()
        memory[0] = c.sizeof(memory)
        if not win.GetSystemTimes(c.byref(idle), c.byref(kernel), c.byref(user)) or not win.GlobalMemoryStatusEx(memory):
            raise OSError("System counters unavailable")
        return kernel.value + user.value, idle.value, memory[1], memory[2]
    return linux_totals()


def capacity(total, available):
    used = total - available
    return dict(total=total, used=used, percent=round(100 * used / total, 1))


class Monitor:
    def __init__(self, jobs):
        self.jobs = jobs
        self.lock = threading.Lock()
        self.seen = {}
        self.history = deque(maxlen=721)
        self.resources = {}
        self.previous = None
        self.disk = None
        self.next_disk = 0
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True, name="workbench-monitor")

    def touch(self, token_hash):
        with self.lock:
            self.seen[token_hash] = int(time.time())

    def sample(self, now):
        cpu = memory = None
        try:
            total, idle, size, free = system_totals()
            if self.previous and total > self.previous[0]:
                busy = 1 - (idle - self.previous[1]) / (total - self.previous[0])
                cpu = round(100 * min(1, max(0, busy)), 1)
            self.previous = (total, idle)
            memory = capacity(size, free)
        except (OSError, ValueError, IndexError, KeyError, ArithmeticError, AttributeError):
            self.previous = None
        if now >= self.next_disk:
            try:
                disk = shutil.disk_usage(self.jobs.db.path.parent)
                self.disk = capacity(disk.total, disk.free)
            except (OSError, ArithmeticError):
                self.disk = None
            self.next_disk = now + 60
        with self.lock:
            self.resources = dict(at=now, cpu=cpu, memory=memory, disk=self.disk, cores=os.cpu_count())

    def snapshot(self, now, details=False, users=False):
        with self.lock:
            seen = self.seen.copy()
        accounts = {}
        with self.jobs.db.connection() as db:
            db.execute("BEGIN")
            valid_tokens = set()
            for s in db.execute("""SELECT u.id,u.username,u.admin_note,s.token_hash,s.created_at
                FROM sessions s JOIN users u ON s.user_id=u.id
                WHERE u.enabled=1 AND u.role='user' AND s.expires_at>?""", (now,)):
                valid_tokens.add(s["token_hash"])
                row = accounts.setdefault(s["id"], dict(username=s["username"], note=s["admin_note"],
                    login=0, last=0, running=0, queued=0))
                row["login"] = max(row["login"], s["created_at"])
                row["last"] = max(row["last"], seen.get(s["token_hash"], s["created_at"]))
            limits = TaskLimits.read(db, self.jobs.settings)
            counts = Counter()
            tasks = []
            if details:
                records = db.execute("""SELECT j.id,j.owner_id,u.username,u.admin_note,j.status,j.created_at,
                    j.started_at,CASE WHEN json_valid(j.request_json) THEN
                    CASE WHEN json_type(j.request_json,'$.camera_view')='object' THEN 'view'
                         WHEN length(json_extract(j.request_json,'$.style_prompt'))>0 THEN 'style'
                         WHEN json_array_length(j.request_json,'$.annotations')>0 THEN 'annotation'
                         ELSE json_extract(j.request_json,'$.mode') END END AS mode
                    FROM generation_jobs j JOIN users u ON u.id=j.owner_id
                    WHERE j.status IN ('queued','running') ORDER BY j.status DESC,j.created_at,j.rowid""")
                modes = {'view':'改变视角', 'style':'风格转换', 'annotation':'空间标注',
                         'text_to_image':'文生图', 'image_to_image':'图片编辑', 'inpaint':'局部修改',
                         'upscale':'画质放大', 'analyze':'智能分析'}
                for r in records:
                    status = r["status"]
                    counts[status] += 1
                    if r["owner_id"] in accounts:
                        accounts[r["owner_id"]][status] += 1
                    tasks.append(dict(id=r["id"], username=r["username"], note=r["admin_note"],
                                      status=status, operation=modes.get(r["mode"], "其他"),
                                      since=r["started_at"] or r["created_at"]))
            else:
                counts.update(dict(db.execute("""SELECT status,count(*) FROM generation_jobs
                    WHERE status IN ('queued','running') GROUP BY status""")))
        if not details:
            with self.lock:
                for token in seen.keys() - valid_tokens:
                    self.seen.pop(token, None)
        for item in accounts.values():
            age = now - item["last"]
            item["state"] = "online" if age <= 60 else "away" if age <= 300 else "offline"
        states = Counter(item["state"] for item in accounts.values())
        result = dict(at=now, logged=len(accounts), online=states["online"], away=states["away"],
                      running=counts["running"], queued=counts["queued"], limits=limits.model_dump())
        if details:
            result["tasks"] = tasks
        if users:
            result["users"] = sorted(accounts.values(), key=lambda item: -item["last"])
        return result

    def tick(self):
        now = int(time.time())
        self.sample(now)
        totals = self.snapshot(now)
        with self.lock:
            mem = self.resources["memory"]
            self.history.append(dict(at=now, cpu=self.resources["cpu"], memory=mem and mem["percent"],
                                     **{k: totals[k] for k in ("online", "running", "queued")}))

    def run(self):
        while not self.stop_event.is_set():
            try:
                self.tick()
            except Exception:
                # Monitoring must never stop the worker or application startup.
                pass
            self.stop_event.wait(5)

    def stop(self):
        self.stop_event.set()
        if self.thread.ident is not None:
            self.thread.join(timeout=2)


@router.get("/monitor")
def overview(request: Request, users: bool = False):
    monitor = request.app.state.monitor
    now = int(time.time())
    data = monitor.snapshot(now, details=True, users=users)
    with monitor.lock:
        data["resources"] = monitor.resources if monitor.resources.get("at", 0) >= now - 15 else None
        data["history"] = [p for p in monitor.history if p["at"] >= now - 3600]
    return data
