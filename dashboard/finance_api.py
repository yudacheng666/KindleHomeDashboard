"""Finance-only API adapter. HTTP integration must enforce trusted origin and TLS."""
from hmac import compare_digest
import re
import sqlite3
from contextlib import closing

from .finance import day, month


class FinanceAPI:
    def __init__(self, store, token):
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
            raise ValueError("invalid finance access token")
        self.store = store
        self.token = token

    def authorized(self, header, *, secure):
        return bool(secure and isinstance(header, str) and header.isascii()
                    and header.startswith("Bearer ")
                    and compare_digest(header[7:], self.token))

    def view(self, when, period):
        day(when)
        month(period)
        with closing(self.store.connect()) as db:
            db.row_factory = sqlite3.Row
            categories = [dict(row) for row in db.execute(
                "SELECT id,kind,name FROM category ORDER BY kind,name")]
            items = [dict(row) for row in db.execute("""
                SELECT i.id,i.category,i.name,c.kind,
                  (SELECT cents FROM balance b WHERE b.item=i.id AND b.day<=?
                   ORDER BY b.day DESC LIMIT 1) AS cents
                FROM item i JOIN category c ON c.id=i.category
                ORDER BY c.kind,i.name
            """, (when,))]
            flows = [dict(row) for row in db.execute("""
                SELECT f.id,f.category,f.day,f.cents,f.note,c.kind,c.name
                FROM flow f JOIN category c ON c.id=f.category
                WHERE substr(f.day,1,7)=? ORDER BY f.day DESC,f.id DESC
            """, (period,))]
        return {"categories": categories, "items": items, "flows": flows,
                "totals": self.store.net_worth(when),
                "report": self.store.monthly_report(period)}

    def dispatch(self, body):
        if not isinstance(body, dict):
            raise ValueError("invalid request")
        action = body.get("action")
        s = self.store
        try:
            if action == "view":
                return self.view(body["day"], body["month"])
            if action == "category":
                return {"id": s.add_category(body["kind"], body["name"])}
            if action == "item":
                return {"id": s.add_item(body["category"], body["name"])}
            if action == "balance":
                s.set_balance(body["item"], body["day"], body["cents"])
            elif action == "budget":
                s.set_budget(body["category"], body["month"], body["cents"])
            elif action == "flow":
                return {"id": s.add_flow(body["category"], body["day"],
                                         body["cents"], body.get("note", ""))}
            else:
                raise ValueError("invalid action")
        except sqlite3.IntegrityError:
            raise ValueError("invalid or duplicate record") from None
        return {"ok": True}
