"""Process-safe workflow and stage metadata in a dedicated DuckDB registry."""
from contextlib import contextmanager
from pathlib import Path
import fcntl
import duckdb
from .util import now

class Registry:
    def __init__(self,root):
        self.root=Path(root).resolve();self.root.mkdir(parents=True,exist_ok=True)
        self.db=self.root/"registry.duckdb";self.lock=self.root/".registry.lock"
        with self.connect() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS workflows(id VARCHAR PRIMARY KEY,profile VARCHAR,status VARCHAR,
                       created_at VARCHAR,finished_at VARCHAR,message VARCHAR)""")
            c.execute("""CREATE TABLE IF NOT EXISTS stages(workflow_id VARCHAR,ordinal INTEGER,name VARCHAR,status VARCHAR,
                       artifact_id VARCHAR,manifest_sha256 VARCHAR,relative_path VARCHAR,started_at VARCHAR,finished_at VARCHAR,
                       message VARCHAR,PRIMARY KEY(workflow_id,name))""")

    @contextmanager
    def connect(self):
        with self.lock.open("a") as f:
            fcntl.flock(f,fcntl.LOCK_EX)
            con=duckdb.connect(str(self.db))
            try:yield con
            finally:con.close();fcntl.flock(f,fcntl.LOCK_UN)

    def create(self,run,profile):
        with self.connect() as c:
            c.execute("INSERT INTO workflows VALUES (?,?,? ,?,NULL,NULL)",[run,profile,"QUEUED",now()])
    def status(self,run,status,message=None):
        with self.connect() as c:
            c.execute("UPDATE workflows SET status=?,message=?,finished_at=? WHERE id=?",
                      [status,message,now() if status in {"COMPLETE","FAILED","INTERRUPTED"} else None,run])
    def start_stage(self,run,ordinal,name):
        with self.connect() as c:
            c.execute("INSERT INTO stages VALUES (?,?,?,?,NULL,NULL,NULL,?,NULL,NULL)",[run,ordinal,name,"RUNNING",now()])
    def finish_stage(self,run,name,status,artifact=None,digest=None,path=None,message=None):
        with self.connect() as c:
            c.execute("UPDATE stages SET status=?,artifact_id=?,manifest_sha256=?,relative_path=?,finished_at=?,message=? WHERE workflow_id=? AND name=?",
                      [status,artifact,digest,path,now(),message,run,name])

    def _rows(self,sql,args=()):
        with self.connect() as c:
            query=c.execute(sql,args)
            return [dict(zip([col[0] for col in query.description],row)) for row in query.fetchall()]
    def list(self):return self._rows("SELECT * FROM workflows ORDER BY created_at DESC LIMIT 1000")
    def get(self,run):
        rows=self._rows("SELECT * FROM workflows WHERE id=?",[run])
        if not rows:raise KeyError("Unknown workflow")
        return {**rows[0],"stages":self._rows("SELECT ordinal,name,status,artifact_id,manifest_sha256,relative_path,started_at,finished_at,message FROM stages WHERE workflow_id=? ORDER BY ordinal",[run])}
