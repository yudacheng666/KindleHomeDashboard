"""Three independent driving groups; private configuration, RAM-only snapshots."""
import base64
import copy
from datetime import datetime, timezone
import json
import os
import stat
import tempfile
from threading import Event, RLock, Thread
import time
from uuid import uuid4
from zoneinfo import ZoneInfo

from .driving import Amap, DrivingLedger, DrivingError, DrivingBlocked, point
from .runtime import parse_schedule
from .trip_store import TripStore

DEFAULT = {"enabled": False, "consent": False, "map_permission": False,
           "interval": 120, "groups": []}
INTERVALS = (60, 120, 180, 300)
STALE = 240
EXPIRE = 600
MAP_DEMAND_SECONDS = 45


def config(value):
    if not isinstance(value, dict) or set(value) != set(DEFAULT):
        raise ValueError("invalid_driving_config")
    for key in ("enabled", "consent", "map_permission"):
        if type(value[key]) is not bool:
            raise ValueError("invalid_driving_config")
    if type(value["interval"]) is not int or value["interval"] not in INTERVALS:
        raise ValueError("invalid_driving_interval")
    groups = value["groups"]
    if not isinstance(groups, list) or len(groups)>3:
        raise ValueError("invalid_driving_groups")
    if value["enabled"] and (not value["consent"] or not value["map_permission"] or not groups):
        raise ValueError("driving_consent_required")
    result = []
    for group in groups:
        if not isinstance(group,dict) or set(group)!={"name","origin","destination","enabled","windows"}:
            raise ValueError("invalid_driving_group")
        name=group["name"]
        if not isinstance(name,str) or not 1<=len(name.strip())<=40 or any(ord(c)<32 for c in name):
            raise ValueError("invalid_driving_name")
        origin,destination=point(group["origin"]),point(group["destination"])
        if origin==destination:
            raise ValueError("same_driving_endpoints")
        enabled,windows=parse_schedule({"enabled":group["enabled"],"windows":group["windows"]})
        result.append({"name":name.strip(),"origin":origin,"destination":destination,"enabled":enabled,
                       "windows":[{"days":list(w.days),"start":w.start,"end":w.end} for w in windows]})
    return {**value,"groups":result}


class DrivingService:
    def __init__(self,directory,env,*,clock=lambda: datetime.now(timezone.utc),
                 monotonic=time.monotonic,timezone_name="Asia/Shanghai",transport=None,image_transport=None):
        root=TripStore(directory).path.parent
        self.path=root/"driving-settings.json"
        self.clock,self.monotonic=clock,monotonic
        self.zone=ZoneInfo(timezone_name)
        self.lock=RLock()
        self.stop,self.wake=Event(),Event()
        self.thread=None
        self.settings=config(DEFAULT)
        self.records,self.due,self.failures={},{},{}
        self.generation=0
        self.direction_epoch=uuid4().hex
        self.reversed=set()
        self.direction_versions={}
        self.reverse_after={}
        self.error=""
        self.ledger,self.provider=None,None
        self.search_busy=False
        self.search_after=0
        self.map_requested_until=0
        try:
            if self.path.exists() or self.path.is_symlink():
                fd=os.open(self.path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
                with os.fdopen(fd,"rb") as f:
                    info=os.fstat(f.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_mode&0o077 or info.st_size>16384:
                        raise ValueError("invalid_settings_storage")
                    self.settings=config(json.loads(f.read(16385)))
                if not (root/"driving-budget.sqlite3").exists():
                    raise ValueError("missing_driving_budget")
            self.ledger=DrivingLedger(str(root),clock)
        except Exception:
            self.error="storage_error"
            return
        try:
            key=env.get("KHD_AMAP_KEY","")
            if key:
                options={}
                if transport is not None: options["transport"]=transport
                if image_transport is not None: options["image_transport"]=image_transport
                self.provider=Amap(key,self.ledger,**options)
        except ValueError:
            self.error="credential_error"

    def settings_view(self):
        with self.lock:
            usage=self.ledger.usage() if self.ledger else None
            return {**copy.deepcopy(self.settings),"configured":self.provider is not None,
                    "budget":usage,"error":self.error}

    def configure(self,value):
        value=config(value)
        with self.lock:
            if not self.ledger or self.error=="storage_error":
                raise ValueError("driving_storage_unavailable")
            if value==self.settings:
                return self.settings_view()
            fd,temp=tempfile.mkstemp(prefix=".driving-",dir=self.path.parent)
            try:
                with os.fdopen(fd,"w",encoding="utf-8") as out:
                    json.dump(value,out,ensure_ascii=False)
                    out.flush()
                    os.fsync(out.fileno())
                os.replace(temp,self.path)
                directory=os.open(self.path.parent,os.O_RDONLY|os.O_DIRECTORY)
                try: os.fsync(directory)
                finally: os.close(directory)
            finally:
                if os.path.exists(temp): os.unlink(temp)
            self.settings=value
            self.generation+=1
            self.direction_epoch=uuid4().hex
            self.reversed.clear()
            self.direction_versions.clear()
            self.reverse_after.clear()
            self.records.clear()
            self.map_requested_until=0
            self.due.clear()
            self.failures.clear()
            self.wake.set()
            return self.settings_view()

    def search_locations(self,body):
        if not isinstance(body,dict) or set(body)!={"keyword","region","consent"} or body["consent"] is not True:
            raise ValueError("driving_search_consent_required")
        with self.lock:
            if not self.provider or self.stop.is_set():
                return {"status":"not_configured","locations":[]}
            if self.search_busy or self.monotonic()<self.search_after:
                return {"status":"wait","locations":[]}
            self.search_busy=True
        try:
            return {"status":"ok","locations":self.provider.search(body["keyword"],body["region"])}
        except DrivingBlocked:
            return {"status":"blocked","locations":[]}
        except DrivingError as exc:
            return {"status":str(exc) if str(exc) in ("search_permission_required","request_limit") else "unavailable","locations":[]}
        finally:
            with self.lock:
                self.search_after=self.monotonic()+3
                self.search_busy=False

    def _active(self,group):
        if not self.settings["enabled"] or not self.settings["consent"] or not self.settings["map_permission"]:
            return False
        enabled,windows=parse_schedule({"enabled":group["enabled"],"windows":group["windows"]})
        local=self.clock().astimezone(self.zone)
        return enabled and any(w.contains(local) for w in windows)

    def _direction_revision(self,i):
        return f"{self.direction_epoch}:{i}:{self.direction_versions.get(i,0)}"

    def reverse(self,body):
        if not isinstance(body,dict) or set(body)!={"group","revision"} or type(body["group"]) is not int or not isinstance(body["revision"],str):
            raise ValueError("invalid_driving_direction")
        i=body["group"]
        with self.lock:
            if not 0<=i<len(self.settings["groups"]) or body["revision"]!=self._direction_revision(i):
                return {"status":"stale"}
            if self.stop.is_set() or not self.provider or not self.ledger or self.error:
                return {"status":"unavailable"}
            usage=self.ledger.usage()
            if usage["blocked"]:
                return {"status":"blocked"}
            if not usage["lbs"]["remaining"]:
                return {"status":"request_limit"}
            if not self._active(self.settings["groups"][i]):
                return {"status":"paused"}
            now=self.monotonic()
            if now<self.reverse_after.get(i,0):
                return {"status":"wait"}
            self.reverse_after[i]=now+15
            self.reversed.symmetric_difference_update({i})
            self.direction_versions[i]=self.direction_versions.get(i,0)+1
            self.records.pop(i,None)
            self.failures.pop(i,None)
            self.due[i]=now
            self.wake.set()
            return {"status":"ok"}

    def step(self):
        # Only the scheduler makes automatic vendor calls. Route work takes
        # priority; a detail-page read leases map demand for 45 seconds.
        with self.lock:
            if self.stop.is_set() or not self.provider or not self.ledger:
                return
            usage=self.ledger.usage()
            if usage["blocked"] or not usage["lbs"]["remaining"]:
                return
            groups=self.settings["groups"]
            now=self.monotonic()
            for i,record in list(self.records.items()):
                if now-record["mono"]>EXPIRE or not self._active(groups[i]):
                    self.records.pop(i,None)
            pending=[i for i,g in enumerate(groups) if self._active(g) and now>=self.due.get(i,0)]
            map_record=None
            if pending:
                i=min(pending,key=lambda j:self.due.get(j,0))
                self.due[i]=now+self.settings["interval"]
            else:
                if now>=self.map_requested_until:
                    return
                candidates=[i for i,r in self.records.items()
                            if r["map_error"]=="map_pending" and now-r["mono"]<=STALE
                            and i not in self.failures and self._active(groups[i])]
                if not candidates:
                    return
                i=min(candidates)
                map_record=self.records[i]
            group=groups[i]
            if i in self.reversed:
                group={**group,"origin":group["destination"],"destination":group["origin"]}
            generation=self.generation
            revision=self._direction_revision(i)
        if map_record is None:
            try:
                routes=self.provider.routes(group["origin"],group["destination"])
                stamp=self.clock().astimezone(self.zone).isoformat()
                fetched=self.monotonic()
            except Exception:
                with self.lock:
                    if generation==self.generation and revision==self._direction_revision(i):
                        count=self.failures.get(i,0)+1
                        self.failures[i]=count
                        self.due[i]=self.monotonic()+min(1800,self.settings["interval"]*2**min(count,4))
                return
            with self.lock:
                if generation==self.generation and revision==self._direction_revision(i) and not self.stop.is_set() and self._active(group):
                    self.records[i]={"routes":[r.view() for r in routes],"_geometry":routes,
                                     "image":None,"map_routes":[],"map_error":"map_pending",
                                     "fetched_at":stamp,"mono":fetched}
                    self.failures.pop(i,None)
            return
        image=None
        map_routes=[]
        map_error=None
        try:
            mime,raw,indices=self.provider.map(group["origin"],group["destination"],map_record["_geometry"])
            map_routes=list(indices)
            image="data:"+mime+";base64,"+base64.b64encode(raw).decode("ascii")
        except DrivingError as exc:
            category=str(exc)
            map_error=category if category in ("map_url_too_long","map_geometry_unavailable","map_http_error","map_unavailable","map_too_large","invalid_map","provider_rejected_request","provider_blocked","request_limit") else "map_unavailable"
        except Exception:
            map_error="map_unavailable"
        with self.lock:
            if generation==self.generation and revision==self._direction_revision(i) and not self.stop.is_set() and self._active(group) and self.records.get(i) is map_record:
                map_record.update(image=image,map_routes=map_routes,map_error=map_error)
                map_record.pop("_geometry",None)

    def read(self, *, want_map=False):
        with self.lock:
            now=self.monotonic()
            usage=self.ledger.usage() if self.ledger else None
            limited=bool(usage and not usage["lbs"]["remaining"])
            if want_map and self.provider and usage and not limited and not usage["blocked"] and self.settings["enabled"] and self.settings["consent"] and self.settings["map_permission"] and not self.stop.is_set():
                self.map_requested_until=now+MAP_DEMAND_SECONDS
                self.wake.set()
            rows=[]
            for i,group in enumerate(self.settings["groups"]):
                record=self.records.get(i)
                active=self._active(group)
                age=now-record["mono"] if record else EXPIRE+1
                if not active or age<0 or age>EXPIRE:
                    self.records.pop(i,None)
                    record=None
                if not self.settings["enabled"] or not group["enabled"]: status="disabled"
                elif self.error: status=self.error
                elif not self.provider: status="not_configured"
                elif not active: status="paused"
                elif usage and usage["blocked"]: status="blocked"
                elif limited: status="request_limit"
                elif not record: status="unavailable" if i in self.failures else "waiting"
                elif age>STALE or i in self.failures: status="stale"
                else: status="ok"
                rows.append({"name":group["name"],"status":status,
                             "reversed":i in self.reversed,"direction_revision":self._direction_revision(i),
                             "can_switch":bool(active and self.provider and usage and not usage["blocked"] and not limited and not self.error and not self.stop.is_set()),
                             "routes":record["routes"] if record else [],
                             "image":record["image"] if record else None,
                             "map_routes":record["map_routes"] if record else [],
                             "map_error":("request_limit" if limited else "provider_blocked" if usage and usage["blocked"] else "map_pending" if age<=STALE and i not in self.failures else "map_unavailable") if record and record["map_error"]=="map_pending" else record["map_error"] if record else None,
                             "fetched_at":record["fetched_at"] if record else None})
            return {"enabled":self.settings["enabled"],"groups":copy.deepcopy(rows),"source":"高德地图"}

    def _loop(self):
        while not self.stop.is_set():
            try: self.step()
            except Exception:
                with self.lock:
                    self.error="storage_error"
                    self.records.clear()
                return
            self.wake.wait(2)
            self.wake.clear()

    def start(self):
        if self.thread is not None or self.stop.is_set():
            raise RuntimeError("driving_already_started")
        self.thread=Thread(target=self._loop,name="driving-scheduler",daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.thread is not None:
            self.thread.join(timeout=15)
            if self.thread.is_alive():
                raise RuntimeError("driving_scheduler_not_stopped")
