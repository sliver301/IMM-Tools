# -*- coding: utf-8 -*-
"""IMM Worksets: elements on the wrong workset, and approvals.

An element is "misplaced" when the first workset filter that matches it
sends it to another workset than the one it is on. It may have been placed
before the plugin, while the watcher was off, moved by hand, or a filter or
workset changed since.

An approval says "this element may stay on this workset". Approvals are
shared with the team: each user's record (imm_ws_store) holds
  "approved":   {"<element id>": {"ws": <workset id>, "t": iso}}
  "unapproved": {"<element id>": iso}
and the newest event for an element wins. An approval only counts while the
element is still on the workset it was approved on.
"""
import datetime

from Autodesk.Revit.DB import (
    BuiltInParameter, CheckoutStatus, WorksharingUtils
)

import imm_ws_common as common
import imm_ws_core as core
import imm_ws_filters as wsf
import imm_ws_store as store

BAD = 'bad'      # on the wrong workset, not approved (red)
OK = 'ok'        # on another workset than its filter says, approved (green)


def stamp():
    """Time with microseconds, so approve-then-unapprove never ties."""
    return datetime.datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S.%f')


# --------------------------------------------------------------------------
# approvals
# --------------------------------------------------------------------------
def merge_approvals(records):
    """{element id: workset id it is approved on} from everybody's records."""
    latest = {}
    for user, rec in records.items():
        for eid, info in (rec.get('approved') or {}).items():
            try:
                t, ws = info.get('t') or '', int(info.get('ws'))
            except Exception:
                continue
            if t > latest.get(eid, ('', None))[0]:
                latest[eid] = (t, ws)
        for eid, t in (rec.get('unapproved') or {}).items():
            t = t or ''
            if t > latest.get(eid, ('', None))[0]:
                latest[eid] = (t, None)
    out = {}
    for eid, (t, ws) in latest.items():
        if ws is not None:
            try:
                out[int(eid)] = ws
            except Exception:
                pass
    return out


def write_approvals(doc, me, changes):
    """changes = {element id: workset id (approve) or None (remove approval)}.
    Opens its own transaction."""
    if not changes:
        return

    def work():
        record = store.read_user(doc, me)
        approved = record.setdefault('approved', {})
        unapproved = record.setdefault('unapproved', {})
        now = stamp()
        for eid, ws in changes.items():
            key = str(int(eid))
            if ws is None:
                approved.pop(key, None)
                unapproved[key] = now
            else:
                approved[key] = {'ws': int(ws), 't': now}
                unapproved.pop(key, None)
        store.write_user(doc, me, record)
    core.run_in_transaction(doc, 'Approve workset placement', work)


# --------------------------------------------------------------------------
# the scan
# --------------------------------------------------------------------------
class Item(object):
    """One element whose filter sends it to another workset."""
    __slots__ = ('eid', 'ws', 'target', 'filter_name', 'status', 'movable')

    def __init__(self, eid, ws, target, filter_name, status, movable):
        self.eid = eid
        self.ws = ws
        self.target = target
        self.filter_name = filter_name
        self.status = status
        self.movable = movable


class Audit(object):
    def __init__(self):
        self.items = []
        self.by_eid = {}
        self.by_ws = {}          # {ws: {'bad': n, 'ok': n}}

    def add(self, item):
        self.items.append(item)
        self.by_eid[item.eid] = item
        entry = self.by_ws.setdefault(item.ws, {BAD: 0, OK: 0})
        entry[item.status] += 1

    def bad(self):
        return [i for i in self.items if i.status == BAD]

    def counts(self, ws):
        entry = self.by_ws.get(ws) or {}
        return entry.get(BAD, 0), entry.get(OK, 0)


def scan(doc, compiled, approvals=None, ws_only=None):
    """Every placed element a filter sends elsewhere. ws_only: just the
    elements on that workset."""
    audit = Audit()
    if not compiled:
        return audit
    approvals = approvals or {}
    cats = set()
    for c in compiled:
        cats |= c.cats
    for el in wsf.placed_elements(doc, cats):
        try:
            ws = el.WorksetId.IntegerValue
            if ws_only is not None and ws != int(ws_only):
                continue
        except Exception:
            continue
        c = wsf.first_match(compiled, el)
        if c is None or c.ws == ws:
            continue
        try:
            # Revit decides the workset of some elements (sketch lines,
            # nested parts): the parameter is read-only, leave them alone
            p = el.get_Parameter(BuiltInParameter.ELEM_PARTITION_PARAM)
            if p is None or p.IsReadOnly:
                continue
        except Exception:
            continue
        movable = True
        try:
            if WorksharingUtils.GetCheckoutStatus(doc, el.Id) == CheckoutStatus.OwnedByOtherUser:
                movable = False
        except Exception:
            pass
        eid = common.eid_int(el.Id)
        status = OK if approvals.get(eid) == ws else BAD
        audit.add(Item(eid, ws, c.ws, c.name, status, movable))
    return audit


def scan_model(doc, records=None, filters=None):
    """Scan with the model's saved filters (or the given ones) and approvals."""
    records = records if records is not None else store.read_all(doc)
    if filters is None:
        filters = wsf.merge_filters(records)
    return scan(doc, wsf.compile_all(filters, doc=doc), merge_approvals(records))


# --------------------------------------------------------------------------
# moving
# --------------------------------------------------------------------------
def move(doc, pairs, name='Move to filter worksets'):
    """pairs = [(element id, workset id)]. Returns (moved, failed)."""
    done = [0]
    failed = [0]

    def work():
        for eid, ws in pairs:
            try:
                el = doc.GetElement(common.make_eid(eid))
                p = core.partition_param(el) if el is not None else None
                if p is None:
                    failed[0] += 1
                    continue
                p.Set(int(ws))
                done[0] += 1
            except Exception:
                failed[0] += 1
    core.run_in_transaction(doc, name, work)
    return done[0], failed[0]
