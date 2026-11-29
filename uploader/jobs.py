"""Job store untuk upload async: status, log streaming, cancel, resume."""
import json
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional


class Job:
    def __init__(self, job_id: str, job_dir: Path, account: int = 1):
        self.id = job_id
        self.dir = job_dir
        self._lock = threading.Lock()
        self.data: Dict[str, Any] = {
            "id": job_id,
            "status": "queued",  # queued|running|done|failed|cancelled
            "account": account,
            "run_dir": str(job_dir),
            "npc_id": None,
            "npc_code": "",
            "logs": [],
            "steps": [],  # [{kind,index,name,state}]
            "total": 0,  # ekspektasi langkah (pose+bg), untuk persen progres
            "error": "",
            "created_at": datetime.now().isoformat(),
            "finished_at": None,
        }
        self._cancel = False
        self.dir.mkdir(parents=True, exist_ok=True)
        self._save()

    def _save(self):
        try:
            tmp = self.dir / "job.json.tmp"
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.dir / "job.json")
        except Exception:
            pass

    def log(self, msg: str):
        with self._lock:
            self.data["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")
            # batasi agar file tidak membengkak
            if len(self.data["logs"]) > 2000:
                self.data["logs"] = self.data["logs"][-2000:]
            self._save()
        print(msg, flush=True)

    def set(self, **kw):
        with self._lock:
            self.data.update(kw)
            self._save()

    def set_step(self, kind: str, index: int, name: str, state: str):
        with self._lock:
            for s in self.data["steps"]:
                if s.get("kind") == kind and s.get("index") == index:
                    s.update({"name": name, "state": state})
                    break
            else:
                self.data["steps"].append({"kind": kind, "index": index, "name": name, "state": state})
            self._save()

    def mark_cancel(self):
        with self._lock:
            self._cancel = True
            self._save()

    def is_cancelled(self) -> bool:
        with self._lock:
            return self._cancel

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self.data))


class JobStore:
    def __init__(self, runs_dir: Path):
        self.runs_dir = runs_dir
        self._lock = threading.Lock()
        self._jobs: Dict[str, Job] = {}
        # pulihkan job yang masih ada di disk (status running -> failed saat restart)
        try:
            for child in sorted(runs_dir.iterdir()):
                jf = child / "job.json"
                if child.is_dir() and jf.is_file():
                    try:
                        data = json.loads(jf.read_text(encoding="utf-8"))
                        jid = data.get("id") or child.name
                        job = Job.__new__(Job)
                        job.id = jid
                        job.dir = child
                        job._lock = threading.Lock()
                        job.data = data
                        job._cancel = False
                        if job.data.get("status") in ("queued", "running"):
                            job.data["status"] = "failed"
                            job.data["error"] = "Server restart saat job berjalan"
                            job.data["finished_at"] = datetime.now().isoformat()
                            job._save()
                        self._jobs[jid] = job
                    except Exception:
                        continue
        except Exception:
            pass

    def create(self, account: int = 1, label: str = "char") -> Job:
        jid = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
        safe = "".join(c if (c.isalnum() or c in "-_") else "_" for c in (label or "char"))[:40] or "char"
        job_dir = self.runs_dir / f"{safe}_{jid}"
        job = Job(jid, job_dir, account)
        with self._lock:
            self._jobs[jid] = job
        return job

    def get(self, jid: str) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(jid)

    def list(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            jobs = sorted(self._jobs.values(), key=lambda j: j.data.get("created_at", ""), reverse=True)
        out = []
        for j in jobs[:limit]:
            d = j.snapshot()
            d["logs"] = d.get("logs", [])[-5:]  # ringkas untuk list
            out.append(d)
        return out
