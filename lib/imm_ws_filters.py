# -*- coding: utf-8 -*-
"""IMM Worksets: rule-based filters that decide an element's workset.

They are built exactly like Revit's own view filters: a set of categories,
then rules on the parameters those categories share, grouped in AND / OR
sets that can nest. Each filter sends what it matches to one workset. The
first filter in the list that matches wins; the category mapping is only the
fallback for elements no filter catches.

The rules are turned into Revit's own ElementFilter objects
(ParameterFilterRuleFactory, ElementParameterFilter, LogicalAnd/OrFilter),
so an element matches here exactly when it would match the same filter in
Revit's Filters dialog.

Stored in each user's record (see imm_ws_store):
  "filters": [{
      "id": "f3a9...", "name": "Interior walls",
      "cats": [-2000011, ...],
      "rules": {"set": "and", "items": [
          {"p": -1002500, "pn": "Type Name", "k": "s", "o": "has", "v": "INT", "t": "INT"},
          {"set": "or", "items": [...]}]},
      "ws": 1234, "pos": 3.0, "mod": "2026-12-14T15:30:00", "by": "karim"}],
  "gone": {"<filter id>": "<iso time deleted>"}
The newest edit of a filter wins between users; a deletion wins over older
edits.

A rule may also carry "pa": 1, meaning "every type parameter with this
name". A family's own type parameters (a door's Panel Material, say) are a
separate parameter in each family, so one rule covers them all by name.
"""
import uuid

import clr
import System
clr.AddReference('System.Core')  # HashSet lives here; not loaded yet when Revit starts
from System.Collections.Generic import HashSet, List

from Autodesk.Revit.DB import (
    BuiltInParameter, CheckoutStatus, ElementFilter,
    ElementId, ElementIdSetFilter, ElementIsElementTypeFilter,
    ElementMulticategoryFilter, ElementParameterFilter,
    FilteredElementCollector, LabelUtils, LogicalAndFilter, LogicalOrFilter,
    ParameterElement, ParameterFilterElement, ParameterFilterRuleFactory,
    ParameterFilterUtilities, RevitLinkInstance,
    StorageType, UnitFormatUtils, WorksharingUtils
)

try:
    from Autodesk.Revit.DB import ForgeTypeId, SpecTypeId
except Exception:  # very old Revit
    ForgeTypeId = None
    SpecTypeId = None

import imm_ws_common as common

# kinds of value a parameter holds
K_TEXT = 's'
K_INT = 'i'
K_YESNO = 'b'
K_NUMBER = 'd'
K_ID = 'e'

# (code, label exactly as in Revit, factory method)
OPERATORS = [
    ('eq', 'equals', 'CreateEqualsRule'),
    ('ne', 'does not equal', 'CreateNotEqualsRule'),
    ('gt', 'is greater than', 'CreateGreaterRule'),
    ('ge', 'is greater than or equal to', 'CreateGreaterOrEqualRule'),
    ('lt', 'is less than', 'CreateLessRule'),
    ('le', 'is less than or equal to', 'CreateLessOrEqualRule'),
    ('has', 'contains', 'CreateContainsRule'),
    ('nhas', 'does not contain', 'CreateNotContainsRule'),
    ('bw', 'begins with', 'CreateBeginsWithRule'),
    ('nbw', 'does not begin with', 'CreateNotBeginsWithRule'),
    ('ew', 'ends with', 'CreateEndsWithRule'),
    ('new', 'does not end with', 'CreateNotEndsWithRule'),
    ('val', 'has a value', 'CreateHasValueParameterRule'),
    ('noval', 'has no value', 'CreateHasNoValueParameterRule'),
]
OP_LABEL = dict((c, l) for c, l, m in OPERATORS)
OP_METHOD = dict((c, m) for c, l, m in OPERATORS)
NO_VALUE_OPS = ('val', 'noval')

_COMPARE = ['eq', 'ne', 'gt', 'ge', 'lt', 'le']
OPS_FOR_KIND = {
    K_TEXT: [c for c, l, m in OPERATORS],
    K_INT: _COMPARE + ['val', 'noval'],
    K_NUMBER: _COMPARE + ['val', 'noval'],
    K_YESNO: ['eq', 'ne', 'val', 'noval'],
    K_ID: ['eq', 'ne', 'val', 'noval'],
}

MODE_RULES = 'rules'
MODE_TYPES = 'types'

SET_AND = 'and'
SET_OR = 'or'
SET_LABELS = [(SET_AND, 'AND (All rules must be true)'),
              (SET_OR, 'OR (One or more rules must be true)')]

NUMBER_EPS = 1e-6


# --------------------------------------------------------------------------
# filter records
# --------------------------------------------------------------------------
def new_id():
    return uuid.uuid4().hex[:12]


def empty_set(kind=SET_AND):
    return {'set': kind, 'items': []}


def new_rule():
    return {'p': None, 'pn': '', 'k': K_TEXT, 'o': 'eq', 'v': '', 't': ''}


def new_filter(name, me, pos):
    return {'id': new_id(), 'name': name, 'cats': [], 'rules': empty_set(),
            'ws': None, 'pos': float(pos), 'mod': common.now_iso(), 'by': me}


def is_set(item):
    return isinstance(item, dict) and 'set' in item


def clean_filter(data):
    """A well formed filter dict, or None."""
    if not isinstance(data, dict) or not data.get('id'):
        return None
    out = {
        'id': str(data['id']),
        'name': data.get('name') or 'Filter',
        'cats': [],
        'rules': _clean_set(data.get('rules')),
        'ws': None,
        'pos': 0.0,
        'mod': data.get('mod') or '',
        'by': data.get('by') or '',
    }
    if data.get('auto') is not None:
        try:
            out['auto'] = int(data['auto'])
        except Exception:
            pass
    # Types tab: the filter matches picked types instead of its rules (both kept)
    if data.get('mode') == MODE_TYPES:
        out['mode'] = MODE_TYPES
    types = []
    for t in data.get('types') or []:
        try:
            types.append(int(t))
        except Exception:
            pass
    if types:
        out['types'] = sorted(set(types))
    for c in data.get('cats') or []:
        try:
            out['cats'].append(int(c))
        except Exception:
            pass
    try:
        out['ws'] = int(data['ws']) if data.get('ws') is not None else None
    except Exception:
        out['ws'] = None
    try:
        out['pos'] = float(data.get('pos') or 0)
    except Exception:
        pass
    return out


def _clean_set(data):
    if not is_set(data):
        return empty_set()
    out = {'set': SET_OR if data.get('set') == SET_OR else SET_AND, 'items': []}
    for item in data.get('items') or []:
        if is_set(item):
            out['items'].append(_clean_set(item))
        elif isinstance(item, dict):
            rule = new_rule()
            rule.update(dict((k, item[k]) for k in item if k in rule or k in ('u', 'pa')))
            try:
                rule['p'] = int(rule['p']) if rule['p'] is not None else None
            except Exception:
                rule['p'] = None
            if rule['o'] not in OP_LABEL:
                rule['o'] = 'eq'
            out['items'].append(rule)
    return out


def merge_filters(records):
    """Everybody's filters as one list, ordered as they apply.

    The newest edit of a filter wins; a deletion newer than the last edit
    removes it."""
    best = {}
    gone = {}
    for user, rec in records.items():
        for fid, when in (rec.get('gone') or {}).items():
            if when > gone.get(fid, ''):
                gone[fid] = when
        for f in rec.get('filters') or []:
            f = clean_filter(f)
            if f is None:
                continue
            old = best.get(f['id'])
            if old is None or f['mod'] > old['mod']:
                best[f['id']] = f
    out = [f for fid, f in best.items() if not (fid in gone and gone[fid] >= f['mod'])]
    out.sort(key=lambda f: (f['pos'], f['name'].lower()))
    return out


def category_filter(name, cat_id, ws, me, pos):
    """The default filter for one whole category (what the old category
    mapping did)."""
    f = new_filter(name, me, pos)
    f['cats'] = [int(cat_id)]
    f['auto'] = int(cat_id)
    if ws is not None:
        f['ws'] = int(ws)
    return f


TYPE_NAME_BIPS = ('ALL_MODEL_TYPE_NAME', 'SYMBOL_NAME_PARAM')
FAMILY_NAME_BIPS = ('ALL_MODEL_FAMILY_NAME', 'SYMBOL_FAMILY_NAME_PARAM')


def type_rules(doc, cat_id, family, type_name):
    """Rules that pick out one type: Family Name equals .. and Type Name
    equals .., using whichever of those Revit offers for the category."""
    try:
        ids = List[ElementId]([common.make_eid(cat_id)])
        pids = set(common.eid_int(p) for p in
                   ParameterFilterUtilities.GetFilterableParametersInCommon(doc, ids))
    except Exception:
        pids = set()
    rules = []
    for names, text in ((FAMILY_NAME_BIPS, family), (TYPE_NAME_BIPS, type_name)):
        if not text:
            continue
        for bip_name in names:
            try:
                pid = int(getattr(BuiltInParameter, bip_name))
            except Exception:
                continue
            if pid in pids:
                r = new_rule()
                r.update({'p': pid, 'pn': param_name(doc, pid), 'k': K_TEXT,
                          'o': 'eq', 'v': text, 't': text})
                rules.append(r)
                break
    return rules


def walk_rules(rule_set):
    for item in rule_set.get('items') or []:
        if is_set(item):
            for r in walk_rules(item):
                yield r
        else:
            yield item


# --------------------------------------------------------------------------
# categories and parameters (what Revit offers in its Filters dialog)
# --------------------------------------------------------------------------
def filterable_category_ids():
    out = set()
    try:
        for cid in ParameterFilterUtilities.GetAllFilterableCategories():
            out.add(common.eid_int(cid))
    except Exception:
        pass
    return out


def _bip(pid):
    return System.Enum.ToObject(BuiltInParameter, int(pid))


def param_name(doc, pid):
    try:
        if pid < 0:
            return LabelUtils.GetLabelFor(_bip(pid))
        el = doc.GetElement(common.make_eid(pid))
        return el.Name if el is not None else 'Parameter {}'.format(pid)
    except Exception:
        return 'Parameter {}'.format(pid)


class ParamInfo(object):
    def __init__(self, pid, name):
        self.id = pid
        self.name = name
        self.kind = None
        self.spec = None      # ForgeTypeId TypeId string for numbers
        self.by_name = False  # one per family: rules match them all by name

    def __repr__(self):
        return self.name


def _kind_of(storage, spec_id):
    if storage == StorageType.String:
        return K_TEXT
    if storage == StorageType.Double:
        return K_NUMBER
    if storage == StorageType.ElementId:
        return K_ID
    if storage == StorageType.Integer:
        try:
            if spec_id and SpecTypeId is not None and spec_id == SpecTypeId.Boolean.YesNo.TypeId:
                return K_YESNO
        except Exception:
            pass
        return K_INT
    return K_TEXT


def _definition(doc, pid, cache):
    if pid in cache:
        return cache[pid]
    d = None
    if pid > 0:
        try:
            pe = doc.GetElement(common.make_eid(pid))
            if isinstance(pe, ParameterElement):
                d = pe.GetDefinition()
        except Exception:
            d = None
    cache[pid] = d
    return d


def get_param(doc, el, pid, defs):
    try:
        if pid < 0:
            return el.get_Parameter(_bip(pid))
        d = _definition(doc, pid, defs)
        if d is not None:
            return el.get_Parameter(d)
    except Exception:
        pass
    return None


def _elements_of(doc, cat_ids, types_too=True):
    if not cat_ids:
        return []
    cats = List[ElementId]([common.make_eid(c) for c in cat_ids])
    flt = ElementMulticategoryFilter(cats)
    inst = FilteredElementCollector(doc).WherePasses(flt).WhereElementIsNotElementType()
    if not types_too:
        return inst
    # types first: there are few of them and they carry the type parameters
    types = FilteredElementCollector(doc).WherePasses(flt).WhereElementIsElementType()
    return _chain(types, inst)


def _types_of(doc, cat_ids):
    for c in cat_ids:
        for t in FilteredElementCollector(doc).OfCategoryId(common.make_eid(c)) \
                .WhereElementIsElementType():
            yield t


def _chain(*iterables):
    for it in iterables:
        for x in it:
            yield x


# Parameters Revit's Filters dialog leaves out but a workset filter can still
# test (the rules are checked here, not by a view filter): the thickness of
# floors, roofs and ceilings. {category name: [built-in parameter names]}
EXTRA_PARAMS = {
    'OST_Floors': ['FLOOR_ATTR_DEFAULT_THICKNESS_PARAM', 'FLOOR_ATTR_THICKNESS_PARAM'],
    'OST_Roofs': ['ROOF_ATTR_DEFAULT_THICKNESS_PARAM', 'ROOF_ATTR_THICKNESS_PARAM'],
    'OST_Ceilings': ['CEILING_THICKNESS'],
}


def _extra_ids_for(cat_ids):
    """Extra parameter ids every one of these categories has."""
    from Autodesk.Revit.DB import BuiltInCategory
    out = None
    for c in cat_ids:
        names = []
        for bic_name, params in EXTRA_PARAMS.items():
            try:
                if int(getattr(BuiltInCategory, bic_name)) == int(c):
                    names = params
            except Exception:
                pass
        pids = set()
        for n in names:
            try:
                pids.add(int(getattr(BuiltInParameter, n)))
            except Exception:
                pass
        out = pids if out is None else out & pids
    return sorted(out or [])


def extra_param_ids():
    out = set()
    for params in EXTRA_PARAMS.values():
        for n in params:
            try:
                out.add(int(getattr(BuiltInParameter, n)))
            except Exception:
                pass
    return out


TYPE_SUFFIX = ' (type)'


def real_name(label):
    """The parameter name behind a label in the list."""
    if label and label.endswith(TYPE_SUFFIX):
        return label[:-len(TYPE_SUFFIX)]
    return label


# A link's Shared Site (the named position it sits at in shared coordinates).
# Revit cannot filter on it, so these rules are checked here.
SITE_PID = int(BuiltInParameter.RVT_SHARED_SITE_NAME) if hasattr(BuiltInParameter, 'RVT_SHARED_SITE_NAME') else -1007720
NOT_SHARED = '<Not Shared>'
LOCATION_MARK = ' : location '


def link_site(link):
    """The Shared Site a link instance is placed at, as Revit names it in the
    instance's name ("file.rvt : 1 : location Site A")."""
    try:
        name = link.Name or ''
    except Exception:
        return NOT_SHARED
    if LOCATION_MARK in name:
        return name.split(LOCATION_MARK, 1)[1].strip() or NOT_SHARED
    return NOT_SHARED


def _storage_none(p):
    try:
        return int(p.StorageType) == 0
    except Exception:
        return True


def type_params(doc, cat_ids):
    """{name: set(pid)} for the type parameters the types of every one of
    these categories have, matched by name (a family's own parameters are a
    separate parameter in each family)."""
    out = None
    for c in cat_ids:
        names = {}
        try:
            types = FilteredElementCollector(doc).OfCategoryId(common.make_eid(c)) \
                .WhereElementIsElementType()
        except Exception:
            types = []
        for t in types:
            for p in t.Parameters:
                if _storage_none(p):
                    continue
                try:
                    names.setdefault(p.Definition.Name, set()).add(common.eid_int(p.Id))
                except Exception:
                    continue
        if out is None:
            out = names
        else:
            out = dict((n, out[n] | names[n]) for n in out if n in names)
    return out or {}


def ids_named(doc, cat_ids, name, cache=None):
    """The type parameters of these categories with this name (one per
    family that has it, families loaded later included)."""
    key = tuple(sorted(cat_ids or []))
    if cache is None:
        cache = {}
    if key not in cache:
        cache[key] = type_params(doc, cat_ids or [])
    return cache[key].get(name) or set()


def _family_param(doc, pid):
    """A family's own parameter (not shared, not built in): each family
    has its own, so rules match it by name."""
    if pid < 0:
        return False
    try:
        from Autodesk.Revit.DB import SharedParameterElement
        el = doc.GetElement(common.make_eid(pid))
        return isinstance(el, ParameterElement) and not isinstance(el, SharedParameterElement)
    except Exception:
        return False


def _params_on_elements(doc, cat_ids, limit=200):
    """Parameter ids (built-in negative, shared/project positive) that the
    first elements of these categories all have."""
    common_ids = None
    n = 0
    for el in _elements_of(doc, cat_ids, types_too=False):
        if n >= limit:
            break
        n += 1
        ids = set()
        for p in el.Parameters:
            try:
                ids.add(common.eid_int(p.Id))
            except Exception:
                continue
        common_ids = ids if common_ids is None else (common_ids & ids)
    return sorted(common_ids or [])


def common_params(doc, cat_ids, scan_limit=1500):
    """The parameters Revit offers for rules on these categories, with the
    kind of value each holds. Sorted by name, like Revit's list."""
    if not cat_ids:
        return []
    # categories Revit's view filters do not take (Lines, links, scope boxes...):
    # Revit gives next to nothing for them, so their elements' own parameters
    # are used (Line Style, Length, ...)
    allowed = filterable_category_ids()
    outside = [c for c in cat_ids if allowed and c not in allowed]
    inside = [c for c in cat_ids if c not in outside]
    pids = []
    if inside:
        ids = List[ElementId]([common.make_eid(c) for c in inside])
        try:
            pids = [common.eid_int(p) for p in
                    ParameterFilterUtilities.GetFilterableParametersInCommon(doc, ids)]
        except Exception:
            pids = []
    if outside:
        on_elements = _params_on_elements(doc, outside)
        if inside:
            keep = set(on_elements)
            pids = [p for p in pids if p in keep]
        else:
            pids = list(on_elements)
        # Revit has two "Category" parameters on some elements: offer one
        seen = set()
        unique = []
        for pid in pids:
            name = param_name(doc, pid)
            if name in seen:
                continue
            seen.add(name)
            unique.append(pid)
        pids = unique
    if not pids and not outside:
        pids = _params_on_elements(doc, cat_ids)
    for pid in _extra_ids_for(cat_ids):
        if pid not in pids:
            pids.append(pid)
    infos = dict((pid, ParamInfo(pid, param_name(doc, pid))) for pid in pids)
    # every type parameter too, also those Revit's Filters dialog leaves out
    # (a family's own Frame Material, a link's File Name): Revit's element
    # filters still check them on the instances
    have = dict((i.name, i) for i in infos.values())
    for name, ids in sorted(type_params(doc, cat_ids).items()):
        label = name
        if name in have:
            if not set(i for i in ids if i > 0) - set([have[name].id]):
                continue             # the same parameter Revit offers
            # a different parameter of the same name (Revit's built-in
            # Frame Material is text; a door family's is a material)
            label = name + TYPE_SUFFIX
            ids = ids - set([have[name].id])
        pid = min(ids)
        info = infos[pid] = ParamInfo(pid, label)
        info.by_name = any(_family_param(doc, i) for i in ids)
    todo = set(infos)
    defs = {}
    n = 0
    for el in _elements_of(doc, cat_ids):
        if not todo or n >= scan_limit:
            break
        n += 1
        for pid in list(todo):
            p = get_param(doc, el, pid, defs)
            if p is None:
                continue
            spec = None
            try:
                spec = p.Definition.GetDataType().TypeId
            except Exception:
                spec = None
            info = infos[pid]
            info.kind = _kind_of(p.StorageType, spec)
            info.spec = spec if info.kind == K_NUMBER else None
            if _storage_none(p) and pid != SITE_PID:
                info.kind = None      # nothing to compare (Project Information...)
            todo.discard(pid)
    for pid in todo:
        info = infos[pid]
        storage = None
        spec = None
        try:
            if pid < 0:
                try:
                    storage = doc.get_TypeOfStorage(_bip(pid))
                except Exception:
                    storage = doc.TypeOfStorage[_bip(pid)]
            else:
                d = _definition(doc, pid, defs)
                spec = d.GetDataType().TypeId if d is not None else None
                storage = _storage_from_spec(spec)
        except Exception:
            storage = None
        info.kind = _kind_of(storage, spec)
        info.spec = spec if info.kind == K_NUMBER else None
        if storage is not None and int(storage) == 0 and pid != SITE_PID:
            info.kind = None          # nothing to compare (Project Information...)
    out = [i for i in infos.values() if i.kind is not None]
    out.sort(key=lambda i: i.name.lower())
    return out


def _storage_from_spec(spec):
    if not spec or SpecTypeId is None:
        return StorageType.String
    try:
        from Autodesk.Revit.DB import UnitUtils
        fid = ForgeTypeId(spec)
        if UnitUtils.IsMeasurableSpec(fid):
            return StorageType.Double
        if spec in (SpecTypeId.Boolean.YesNo.TypeId, SpecTypeId.Int.Integer.TypeId):
            return StorageType.Integer
        if 'reference' in spec.lower() or 'category' in spec.lower():
            return StorageType.ElementId
    except Exception:
        pass
    return StorageType.String


def existing_values(doc, cat_ids, pid, kind, limit=4000, max_values=200, name=None):
    """Values already used in the model, for the value list (Revit shows the
    same). Returns [(text, value)] sorted by text. name: the rule covers
    every family's type parameter of that name: read those."""
    seen = {}
    if pid == SITE_PID:
        for link in FilteredElementCollector(doc).OfClass(RevitLinkInstance):
            text = link_site(link)
            seen[text] = text
        return sorted(seen.items(), key=lambda kv: kv[0].lower())
    defs = {}
    n = 0
    wanted = None
    if name:
        wanted = set([pid]) | set(i for i in ids_named(doc, cat_ids, real_name(name)) if i > 0)
    for el in _elements_of(doc, cat_ids, types_too=True) if not wanted else _types_of(doc, cat_ids):
        if n >= limit or len(seen) >= max_values:
            break
        n += 1
        if wanted:
            p = None
            for q in el.Parameters:
                if common.eid_int(q.Id) in wanted:
                    p = q
                    break
        else:
            p = get_param(doc, el, pid, defs)
        if p is None or not p.HasValue:
            continue
        try:
            if kind == K_ID:
                vid = p.AsElementId()
                if vid is None or common.eid_int(vid) == -1:
                    continue
                text = p.AsValueString() or ''
                if not text:
                    ref = doc.GetElement(vid)
                    text = ref.Name if ref is not None else str(common.eid_int(vid))
                seen[text] = common.eid_int(vid)
            elif kind == K_TEXT:
                text = p.AsString()
                if text:
                    seen[text] = text
            elif kind == K_NUMBER:
                text = p.AsValueString()
                if text:
                    seen[text] = p.AsDouble()
            elif kind in (K_INT, K_YESNO):
                text = p.AsValueString() or str(p.AsInteger())
                seen[text] = p.AsInteger()
        except Exception:
            continue
    return sorted(seen.items(), key=lambda kv: kv[0].lower())


def format_number(doc, spec, value):
    try:
        if spec and ForgeTypeId is not None:
            return UnitFormatUtils.Format(doc.GetUnits(), ForgeTypeId(spec), float(value), False)
    except Exception:
        pass
    return '{:g}'.format(float(value))


def parse_value(doc, kind, spec, text):
    """(ok, value) from what the user typed."""
    text = (text or '').strip() if kind != K_TEXT else (text or '')
    if kind == K_TEXT:
        return True, text
    if kind == K_YESNO:
        low = text.lower()
        if low in ('yes', '1', 'true'):
            return True, 1
        if low in ('no', '0', 'false'):
            return True, 0
        return False, None
    if kind == K_INT:
        try:
            return True, int(text)
        except Exception:
            return False, None
    if kind == K_NUMBER:
        if not text:
            return False, None
        if spec and ForgeTypeId is not None:
            try:
                ref = clr.Reference[System.Double]()
                if UnitFormatUtils.TryParse(doc.GetUnits(), ForgeTypeId(spec), text, ref):
                    return True, ref.Value
            except Exception:
                pass
        try:
            return True, float(text)
        except Exception:
            return False, None
    return False, None


# --------------------------------------------------------------------------
# rules -> Revit ElementFilter
# --------------------------------------------------------------------------
def rule_complete(rule):
    if rule.get('p') is None:
        return False
    if rule.get('o') in NO_VALUE_OPS:
        return True
    if rule.get('k') in (K_ID, K_INT, K_YESNO, K_NUMBER):
        return rule.get('v') not in (None, '')
    return rule.get('v') is not None


def _nothing():
    """A filter no element passes."""
    return LogicalAndFilter(ElementIsElementTypeFilter(False), ElementIsElementTypeFilter(True))


def text_passes(op, have, want):
    """A text rule checked here, the way Revit checks it (ignoring case)."""
    if op == 'val':
        return have not in ('', NOT_SHARED)
    if op == 'noval':
        return have in ('', NOT_SHARED)
    a = (have or u'').lower()
    b = (u'{}'.format(want or u'')).lower()
    return {'eq': a == b, 'ne': a != b,
            'has': b in a, 'nhas': b not in a,
            'bw': a.startswith(b), 'nbw': not a.startswith(b),
            'ew': a.endswith(b), 'new': not a.endswith(b),
            'gt': a > b, 'ge': a >= b, 'lt': a < b, 'le': a <= b}.get(op, False)


def _site_filter(rule, doc):
    """Links whose Shared Site passes the rule, as an id filter (Revit has
    no filter for it)."""
    if doc is None:
        return _nothing()
    ids = List[ElementId]()
    for link in FilteredElementCollector(doc).OfClass(RevitLinkInstance):
        if text_passes(rule['o'], link_site(link), rule.get('v')):
            ids.Add(link.Id)
    return ElementIdSetFilter(ids) if ids.Count else _nothing()


def _one_rule(rule, pid):
    F = ParameterFilterRuleFactory
    pid = common.make_eid(pid)
    op = rule['o']
    method = getattr(F, OP_METHOD[op])
    if op in NO_VALUE_OPS:
        fr = method(pid)
    else:
        kind = rule.get('k')
        v = rule.get('v')
        if kind == K_TEXT:
            fr = method(pid, System.String(u'{}'.format(v)))
        elif kind in (K_INT, K_YESNO):
            fr = method(pid, System.Int32(int(v)))
        elif kind == K_NUMBER:
            fr = method(pid, System.Double(float(v)), System.Double(NUMBER_EPS))
        elif kind == K_ID:
            fr = method(pid, common.make_eid(int(v)))
        else:
            return None
    return ElementParameterFilter(fr)


def _rule_filter(rule, doc=None, names=None, cats=None):
    if not rule_complete(rule):
        return None
    if rule['p'] == SITE_PID:
        return _site_filter(rule, doc)
    pids = [rule['p']]
    if rule.get('pa') and doc is not None and rule.get('pn'):
        # every family's parameter of this name, also families loaded later
        pids = sorted(set(pids) | set(i for i in ids_named(doc, cats, real_name(rule['pn']), names)
                                      if i > 0))
    parts = [f for f in (_one_rule(rule, p) for p in pids) if f is not None]
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    return LogicalOrFilter(List[ElementFilter](parts))


def set_filter(rule_set, doc=None, names=None, cats=None):
    parts = []
    for item in rule_set.get('items') or []:
        f = set_filter(item, doc, names, cats) if is_set(item) \
            else _rule_filter(item, doc, names, cats)
        if f is not None:
            parts.append(f)
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    lst = List[ElementFilter](parts)
    if rule_set.get('set') == SET_OR:
        return LogicalOrFilter(lst)
    return LogicalAndFilter(lst)


def uses_types(f):
    return f.get('mode') == MODE_TYPES


def active_rules(f):
    """The rules that decide matches: none while the Types tab is active."""
    if uses_types(f):
        return empty_set()
    return f.get('rules') or empty_set()


def types_filter(type_ids):
    """Elements whose type is one of these (Type parameter equals ...)."""
    parts = []
    pid = common.make_eid(int(BuiltInParameter.ELEM_TYPE_PARAM))
    for tid in type_ids:
        rule = ParameterFilterRuleFactory.CreateEqualsRule(pid, common.make_eid(int(tid)))
        parts.append(ElementParameterFilter(rule))
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    return LogicalOrFilter(List[ElementFilter](parts))


def uses_site(f):
    return not uses_types(f) and any(r.get('p') == SITE_PID for r in walk_rules(f.get('rules') or empty_set()))


def element_filter(f, doc=None, names=None):
    """The whole filter (categories AND rules, or categories AND picked
    types) as one Revit ElementFilter. doc: needed for Shared Site rules and
    rules that match a parameter by name."""
    if not f.get('cats'):
        return None
    cats = ElementMulticategoryFilter(List[ElementId]([common.make_eid(c) for c in f['cats']]))
    if uses_types(f):
        picked = types_filter(f.get('types') or [])
        if picked is None:
            return None          # Types tab with nothing picked: catches nothing
        return LogicalAndFilter(cats, picked)
    rules = set_filter(f.get('rules') or empty_set(), doc, names, f['cats'])
    if rules is None:
        return cats
    return LogicalAndFilter(cats, rules)


def _without_params(rule_set, pids):
    out = {'set': rule_set.get('set'), 'items': []}
    for item in rule_set.get('items') or []:
        if is_set(item):
            out['items'].append(_without_params(item, pids))
        elif item.get('p') not in pids:
            out['items'].append(item)
    return out


def revit_accepts(doc, f):
    """True when Revit itself would accept these rules for these categories
    (its Filters dialog refuses rules on parameters the categories lack)."""
    if uses_types(f):
        return True
    try:
        # rules on parameters Revit's dialog does not offer for any of these
        # categories (thickness, type parameters, Shared Site) are checked
        # here, not by Revit: leave them out
        known = set()
        for c in f.get('cats') or []:
            try:
                known |= set(common.eid_int(p) for p in
                             ParameterFilterUtilities.GetFilterableParametersInCommon(
                                 doc, List[ElementId]([common.make_eid(c)])))
            except Exception:
                pass
        ours = set(r.get('p') for r in walk_rules(f.get('rules') or empty_set())
                   if r.get('p') not in known or r.get('pa'))
        ours |= extra_param_ids()
        rules = _without_params(f.get('rules') or empty_set(), ours)
        flt = set_filter(rules)
        if flt is None:
            return True
        ids = HashSet[ElementId]()
        for c in f.get('cats') or []:
            ids.Add(common.make_eid(c))
        return ParameterFilterElement.ElementFilterIsAcceptableForParameterFilterElement(doc, ids, flt)
    except Exception:
        return False


class Compiled(object):
    def __init__(self, f, flt):
        self.id = f['id']
        self.name = f['name']
        self.ws = f['ws']
        self.cats = set(f['cats'])
        self.flt = flt
        self.f = f
        # Shared Site rules list the matching links: rebuilt per check so a
        # link placed later is judged too
        self.live = uses_site(f)


def compile_all(filters, only_with_workset=True, doc=None):
    out = []
    names = {}
    for f in filters:
        if only_with_workset and f.get('ws') is None:
            continue
        try:
            flt = element_filter(f, doc, names)
        except Exception:
            flt = None
        if flt is not None:
            out.append(Compiled(f, flt))
    return out


def first_match(compiled, el, cat=None):
    if cat is None:
        try:
            cat = common.eid_int(el.Category.Id)
        except Exception:
            return None
    for c in compiled:
        if cat not in c.cats:
            continue
        try:
            flt = element_filter(c.f, el.Document) if c.live else c.flt
            if flt is not None and flt.PassesFilter(el):
                return c
        except Exception:
            continue
    return None


# --------------------------------------------------------------------------
# existing elements
# --------------------------------------------------------------------------
def placed_elements(doc, cat_ids):
    for el in _elements_of(doc, cat_ids, types_too=False):
        try:
            if el.ViewSpecific or el.Category is None:
                continue
        except Exception:
            continue
        yield el


def count_matches(doc, f):
    """How many placed elements in the model this filter catches."""
    flt = element_filter(f, doc)
    if flt is None:
        return 0
    n = 0
    for el in FilteredElementCollector(doc).WhereElementIsNotElementType().WherePasses(flt):
        try:
            if not el.ViewSpecific:
                n += 1
        except Exception:
            continue
    return n


def plan_moves(doc, compiled, me, only=None, shadowed=None):
    """[(element, target ws, filter name)] for placed elements whose filter
    says they belong elsewhere, plus a list of ones we can't touch.
    only: a filter id, to plan just the elements that filter decides.
    shadowed: a dict to fill, with only, {earlier filter name: elements}
    that the only filter matches but an earlier filter decides."""
    if not compiled:
        return [], []
    cats = set()
    for c in compiled:
        if only is None or c.id == only:
            cats |= c.cats
    moves, blocked = [], []
    mine = [c for c in compiled if c.id == only] if only is not None else []
    for el in placed_elements(doc, cats):
        c = first_match(compiled, el)
        if only is not None and c is not None and c.id != only and shadowed is not None \
                and mine and first_match(mine, el) is not None:
            shadowed[c.name] = shadowed.get(c.name, 0) + 1
        if c is None or (only is not None and c.id != only):
            continue
        try:
            if el.WorksetId.IntegerValue == c.ws:
                continue
            # Revit decides the workset of some elements (e.g. reference
            # planes drawn in sketches): the parameter is read-only, skip them
            param = el.get_Parameter(BuiltInParameter.ELEM_PARTITION_PARAM)
            if param is None or param.IsReadOnly:
                continue
        except Exception:
            continue
        try:
            status = WorksharingUtils.GetCheckoutStatus(doc, el.Id)
            if status == CheckoutStatus.OwnedByOtherUser:
                blocked.append((el, c.ws, c.name))
                continue
        except Exception:
            pass
        moves.append((el, c.ws, c.name))
    return moves, blocked


# --------------------------------------------------------------------------
# workset suggestions: read the filter like a person would
# --------------------------------------------------------------------------
MM = 1.0 / 304.8
THICK_PARAMS = ('width', 'thickness', 'default thickness', 'core thickness')
HEIGHT_PARAMS = ('height', 'unconnected height')
CONCRETE_WORDS = ('concrete', 'conc', 'rc', 'reinforced', 'cast', 'precast')
POSITIVE_TEXT_OPS = ('eq', 'has', 'bw', 'ew')

WALLS = -2000011
FLOORS = -2000032


def signature(f):
    import json
    return json.dumps([f.get('name'), sorted(f.get('cats') or []), f.get('rules'),
                       f.get('mode'), f.get('types')], sort_keys=True)


def _add(ev, why, concept, weight, reason):
    if weight > ev.get(concept, 0):
        ev[concept] = weight
        why[concept] = reason


def _numeric_bounds(rule_set):
    """{param name (lower): [low, high]} from the number rules, internal units."""
    out = {}
    for r in walk_rules(rule_set):
        if r.get('k') != K_NUMBER or not rule_complete(r) or r.get('o') in NO_VALUE_OPS:
            continue
        name = (r.get('pn') or '').strip().lower()
        lo, hi = out.get(name, [None, None])
        v = float(r['v'])
        if r['o'] in ('lt', 'le'):
            hi = v if hi is None else min(hi, v)
        elif r['o'] in ('gt', 'ge'):
            lo = v if lo is None else max(lo, v)
        elif r['o'] == 'eq':
            lo = hi = v
        out[name] = [lo, hi]
    return out


def _bound(bounds, names, which):
    vals = [b[which] for n, b in bounds.items() if n in names and b[which] is not None]
    if not vals:
        return None
    return min(vals) if which == 1 else max(vals)


def _text_concepts(core, text):
    tokens = core.name_tokens(text)
    found = core.concepts_of(tokens)
    if any(t in CONCRETE_WORDS for t in tokens):
        found.add('structure')
    return found


def _type_material_names(doc, el_type):
    names = []
    try:
        from Autodesk.Revit.DB import BuiltInParameter as B
        p = el_type.get_Parameter(B.STRUCTURAL_MATERIAL_PARAM)
        if p is not None and p.HasValue:
            m = doc.GetElement(p.AsElementId())
            if m is not None:
                names.append(m.Name)
    except Exception:
        pass
    try:
        cs = el_type.GetCompoundStructure()
        if cs is not None:
            for layer in cs.GetLayers():
                m = doc.GetElement(layer.MaterialId)
                if m is not None:
                    names.append(m.Name)
    except Exception:
        pass
    return names


def _evidence(doc, core, f, sample=150):
    """What the filter says about its elements: {concept: weight} and a
    reason for each."""
    from Autodesk.Revit.DB import BuiltInParameter as B
    ev, why = {}, {}
    cats = set(f.get('cats') or [])

    # 1. its name ("FIN_Floor", "Skirting", "STR walls")
    for c in _text_concepts(core, f.get('name') or ''):
        _add(ev, why, c, 3.0, u'the name says {}'.format(c))

    # 2. text in its rules ("Type Name contains STR", "Material equals Concrete")
    for r in walk_rules(active_rules(f)):
        if r.get('o') not in POSITIVE_TEXT_OPS or not rule_complete(r):
            continue
        text = r.get('t') or (r.get('v') if r.get('k') == K_TEXT else '')
        for c in _text_concepts(core, u'{}'.format(text or '')):
            _add(ev, why, c, 3.0, u'{} {} "{}"'.format(r.get('pn') or 'a rule', OP_LABEL[r['o']], text))

    # 3. sizes in its rules
    bounds = _numeric_bounds(active_rules(f))
    thick_hi = _bound(bounds, THICK_PARAMS, 1)
    height_hi = _bound(bounds, HEIGHT_PARAMS, 1)
    if WALLS in cats:
        if thick_hi is not None and thick_hi <= 50 * MM and height_hi is not None and height_hi <= 200 * MM:
            _add(ev, why, 'skirting', 5.0, 'walls under 50 mm thick and 200 mm high')
        elif height_hi is not None and height_hi <= 200 * MM:
            _add(ev, why, 'skirting', 3.5, 'walls under 200 mm high')
        elif thick_hi is not None and thick_hi <= 50 * MM:
            _add(ev, why, 'finish', 3.0, 'walls under 50 mm thick')
    if FLOORS in cats and thick_hi is not None and thick_hi < 200 * MM:
        _add(ev, why, 'finish', 4.0, 'floors under 200 mm thick')

    # 4. the elements it catches
    flt = None
    try:
        flt = element_filter(f, doc)
    except Exception:
        flt = None
    if flt is None:
        return ev, why
    n = 0
    tally = {}
    concrete = structural = 0
    widths, heights, thicks = [], [], []
    seen_types = {}
    for el in FilteredElementCollector(doc).WhereElementIsNotElementType().WherePasses(flt):
        if n >= sample:
            break
        try:
            if el.ViewSpecific:
                continue
        except Exception:
            continue
        n += 1
        tid = common.eid_int(el.GetTypeId())
        info = seen_types.get(tid)
        if info is None:
            t = doc.GetElement(el.GetTypeId())
            words = set()
            mats = []
            if t is not None:
                fam, name = core._type_names(t)
                words = core.concepts_of(core.name_tokens(fam) + core.name_tokens(name)
                                         + core.name_tokens(core._type_function(t)))
                mats = _type_material_names(doc, t)
            is_conc = any(any(w in CONCRETE_WORDS for w in core.name_tokens(m)) for m in mats)
            info = (words, is_conc)
            seen_types[tid] = info
        for c in info[0]:
            tally[c] = tally.get(c, 0) + 1
        if info[1]:
            concrete += 1
        try:
            p = el.get_Parameter(B.WALL_STRUCTURAL_SIGNIFICANT) or el.get_Parameter(B.FLOOR_PARAM_IS_STRUCTURAL)
            if p is not None and p.AsInteger() == 1:
                structural += 1
        except Exception:
            pass
        try:
            if hasattr(el, 'Width') and common.eid_int(el.Category.Id) == WALLS:
                widths.append(el.Width)
                hp = el.get_Parameter(B.WALL_USER_HEIGHT_PARAM)
                if hp is not None:
                    heights.append(hp.AsDouble())
            elif common.eid_int(el.Category.Id) == FLOORS:
                tp = el.get_Parameter(B.FLOOR_ATTR_THICKNESS_PARAM)
                if tp is not None:
                    thicks.append(tp.AsDouble())
        except Exception:
            pass
    if not n:
        return ev, why
    for c, k in tally.items():
        share = float(k) / n
        if share >= 0.6:
            _add(ev, why, c, 2.0 + share, u'its types say {}'.format(c))
    if float(concrete) / n >= 0.6:
        _add(ev, why, 'structure', 2.5, 'its material is concrete')
    if float(structural) / n >= 0.6:
        _add(ev, why, 'structure', 2.5, 'its elements are structural')

    def median(vals):
        vals = sorted(vals)
        return vals[len(vals) // 2] if vals else None
    w, h, t = median(widths), median(heights), median(thicks)
    if w is not None and h is not None and w <= 50 * MM and h <= 200 * MM:
        _add(ev, why, 'skirting', 3.0, 'its walls are under 50 mm thick and 200 mm high')
    elif w is not None and w <= 30 * MM:
        _add(ev, why, 'finish', 2.0, 'its walls are under 30 mm thick')
    if t is not None and t < 200 * MM:
        _add(ev, why, 'finish', 2.0 if t <= 100 * MM else 1.0, 'its floors are under 200 mm thick')
    return ev, why


def suggest_workset(doc, f, categories, profiles=None):
    """(workset id, reason) that fits this filter best, or None.

    It weighs the categories (Walls -> a walls workset), the filter's name,
    the words and sizes in its rules, and what the matched elements are
    (type names, material, wall height and thickness, floor thickness)."""
    import imm_ws_core as core
    cats = [categories.get(str(c)) for c in f.get('cats') or []]
    cats = [c for c in cats if c is not None]
    if not cats:
        return None
    profiles = profiles if profiles is not None else core._workset_profiles(doc)
    if not profiles:
        return None
    ev, why = _evidence(doc, core, f)
    implied = set()
    for info in cats:
        implied |= core._implied(info)
    # tokens most worksets share (a project prefix like "BEC") say nothing
    counts = {}
    for ws in profiles:
        for t in set(ws['tokens']):
            counts[t] = counts.get(t, 0) + 1
    common_tokens = set(t for t, k in counts.items() if k > max(2, len(profiles) // 2))
    name_tokens = set(t for t in core.name_tokens(f.get('name') or '')
                      if len(t) >= 3 and t not in common_tokens)
    scored = []
    for ws in profiles:
        cat_score = 0.0
        cat_why = None
        for info in cats:
            s, w = core._match(info, ws['tokens'], ws['disc'])
            if s > cat_score:
                cat_score, cat_why = s, u'it fits {}'.format(info.name)
        hits = [c for c in ws['concepts'] if c in ev]
        missing = [c for c in ws['concepts'] if c not in ev and c not in implied]
        overlap = name_tokens & set(ws['tokens'])
        if not cat_score and not hits and not overlap:
            continue
        score = cat_score + sum(ev[c] for c in hits) + 2.0 * len(overlap) - 2.5 * len(missing)
        if hits:
            best = max(hits, key=lambda c: ev[c])
            reason = why[best]
        elif overlap:
            reason = u'the name matches the workset'
        else:
            reason = cat_why
        scored.append((score, ws['id'], reason))
    if not scored:
        return None
    scored.sort(key=lambda x: -x[0])
    if scored[0][0] < 2.5:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.5:
        return None
    return scored[0][1], scored[0][2]
