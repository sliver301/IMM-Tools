# -*- coding: utf-8 -*-
"""IMM Worksets: workset operations, category lists and auto-mapping."""
import re

from System import Enum
from System.Collections.Generic import List

from Autodesk.Revit.DB import (
    BuiltInCategory, BuiltInParameter, CategoryType, DeleteWorksetOption,
    DeleteWorksetSettings, ElementWorksetFilter, FilteredElementCollector,
    FilteredWorksetCollector, RelinquishOptions, SynchronizeWithCentralOptions,
    Transaction, TransactWithCentralOptions, Workset, WorksetDefaultVisibilitySettings,
    WorksetId, WorksetKind, WorksetTable, WorksharingUtils
)

import imm_ws_common as common

TXN = common.TXN_PREFIX


# --------------------------------------------------------------------------
# Transactions
# --------------------------------------------------------------------------
def run_in_transaction(doc, name, func):
    t = Transaction(doc, '{}: {}'.format(TXN, name))
    t.Start()
    try:
        result = func()
        t.Commit()
        return result
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        raise


def _flex(doc, name, func):
    """Some workset calls want a transaction and some refuse one. Try with a
    transaction first, then without."""
    try:
        return run_in_transaction(doc, name, func)
    except Exception as first:
        try:
            return func()
        except Exception as second:
            message = str(second)
            if str(first) != message:
                message = '{}\n{}'.format(first, second)
            raise Exception(message)


# --------------------------------------------------------------------------
# Worksets
# --------------------------------------------------------------------------
def user_worksets(doc):
    items = list(FilteredWorksetCollector(doc).OfKind(WorksetKind.UserWorkset))
    items.sort(key=lambda ws: ws.Name.lower())
    return items


def workset_by_id(doc, ws_id):
    try:
        ws = doc.GetWorksetTable().GetWorkset(WorksetId(int(ws_id)))
        if ws is not None and ws.Kind == WorksetKind.UserWorkset:
            return ws
    except Exception:
        pass
    return None


def workset_by_name(doc, name):
    wanted = (name or '').strip().lower()
    for ws in user_worksets(doc):
        if ws.Name.strip().lower() == wanted:
            return ws
    return None


def active_workset_id(doc):
    try:
        return doc.GetWorksetTable().GetActiveWorksetId().IntegerValue
    except Exception:
        return -1


def set_active(doc, ws_id):
    table = doc.GetWorksetTable()
    target = WorksetId(int(ws_id))
    try:
        table.SetActiveWorksetId(target)
    except Exception:
        run_in_transaction(doc, 'Set active workset',
                           lambda: table.SetActiveWorksetId(target))


def owned_by_other(ws, me):
    return bool(ws.Owner) and ws.Owner != me


def can_receive(ws, me):
    """Can this user put elements on the workset right now?"""
    return ws is not None and ws.Kind == WorksetKind.UserWorkset and not owned_by_other(ws, me)


def count_elements(doc, ws_id):
    try:
        flt = ElementWorksetFilter(WorksetId(int(ws_id)), False)
        return FilteredElementCollector(doc).WherePasses(flt) \
            .WhereElementIsNotElementType().GetElementCount()
    except Exception:
        return 0


def name_is_free(doc, name):
    try:
        return WorksetTable.IsWorksetNameUnique(doc, name)
    except Exception:
        return workset_by_name(doc, name) is None


def create_workset(doc, name, visible=True):
    """visible: shown in all views by default (Revit's own default)."""
    name = (name or '').strip()
    if not name:
        raise Exception('Type a name for the new workset.')
    if not name_is_free(doc, name):
        raise Exception('A workset called "{}" already exists.'.format(name))

    def make():
        ws = Workset.Create(doc, name)
        if not visible:
            WorksetDefaultVisibilitySettings.GetWorksetDefaultVisibilitySettings(doc) \
                .SetWorksetVisibility(ws.Id, False)
        return ws
    return run_in_transaction(doc, 'Create workset', make)


def rename_workset(doc, ws_id, name):
    name = (name or '').strip()
    if not name:
        raise Exception('Type the new name.')
    if not name_is_free(doc, name):
        raise Exception('A workset called "{}" already exists.'.format(name))
    _flex(doc, 'Rename workset',
          lambda: WorksetTable.RenameWorkset(doc, WorksetId(int(ws_id)), name))


def delete_workset(doc, ws_id, move_to_id=None):
    if move_to_id is not None:
        settings = DeleteWorksetSettings(DeleteWorksetOption.MoveElementsToWorkset,
                                         WorksetId(int(move_to_id)))
    else:
        settings = DeleteWorksetSettings()
        settings.DeleteWorksetOption = DeleteWorksetOption.DeleteAllElements
    wid = WorksetId(int(ws_id))
    try:
        if not WorksetTable.CanDeleteWorkset(doc, wid, settings):
            raise Exception('Revit does not allow deleting this workset right now. '
                            'Nobody else may have it checked out or have any of its '
                            'elements borrowed. Sync, then try again.')
    except Exception as ex:
        if 'Revit does not allow' in str(ex):
            raise
    _flex(doc, 'Delete workset', lambda: WorksetTable.DeleteWorkset(doc, wid, settings))


def _central(func):
    """Run a call that talks to the central model. Revit reports an
    unreachable or busy central model as "An internal error has occurred",
    which tells nobody anything: say what it means."""
    try:
        return func()
    except Exception as ex:
        text = u'{}'.format(ex)
        if 'internal error' in text.lower() or not text.strip():
            raise Exception(u'Revit could not reach the central model.')
        raise


def checkout(doc, ws_ids):
    wanted = List[WorksetId]([WorksetId(int(i)) for i in ws_ids])
    got = _central(lambda: WorksharingUtils.CheckoutWorksets(doc, wanted))
    return set(w.IntegerValue for w in got)


def sync(doc, comment='', relinquish_everything=False):
    twc = TransactWithCentralOptions()
    swc = SynchronizeWithCentralOptions()
    swc.SetRelinquishOptions(RelinquishOptions(relinquish_everything))
    swc.SaveLocalBefore = False
    swc.SaveLocalAfter = True
    swc.Comment = comment or 'IMM Workset Manager'
    _central(lambda: doc.SynchronizeWithCentral(twc, swc))


def relinquish_all(doc):
    return _central(lambda: WorksharingUtils.RelinquishOwnership(
        doc, RelinquishOptions(True), TransactWithCentralOptions()))


def relinquish_worksets(doc, ws_ids, me):
    """Give back just these user worksets. Revit relinquishes all your user
    worksets at once, so the others you had are checked out again."""
    keep = [ws.Id for ws in owned_by_me(doc, me) if ws.Id.IntegerValue not in set(int(i) for i in ws_ids)]
    options = RelinquishOptions(False)
    options.UserWorksets = True
    _central(lambda: WorksharingUtils.RelinquishOwnership(doc, options, TransactWithCentralOptions()))
    if keep:
        _central(lambda: WorksharingUtils.CheckoutWorksets(doc, List[WorksetId](keep)))


def owned_by_me(doc, me):
    return [ws for ws in user_worksets(doc) if ws.Owner == me]


# --------------------------------------------------------------------------
# Categories
# --------------------------------------------------------------------------
EXTRA_BICS = ['OST_Grids', 'OST_Levels', 'OST_RvtLinks', 'OST_VolumeOfInterest',
              'OST_CLines', 'OST_Elev']

DATUM_BICS = set(EXTRA_BICS)

# model categories whose elements are not placed by hand on a user workset
SKIP_BICS = set([
    'OST_Materials', 'OST_Sheets', 'OST_ProjectInformation', 'OST_PipeSegments',
    'OST_HVAC_Zones', 'OST_ElectricalLoadClassifications', 'OST_PipeMaterials',
    'OST_ColorFillSchema', 'OST_SectionBox', 'OST_Viewers', 'OST_Views',
    'OST_AnalyticalNodes', 'OST_MEPSystemZone', 'OST_ElectricalDemandFactorDefinitions',
    # settings, results and parts of other elements: nobody places these
    'OST_RoutingPreferences', 'OST_ElectricalInternalCircuits', 'OST_ElectricalCircuit',
    'OST_AnalysisResults', 'OST_AnalysisDisplayStyle', 'OST_DataExchanges',
    'OST_MechanicalEquipmentSet', 'OST_RebarShape', 'OST_ImportObjectStyles',
    'OST_CurtainGrids', 'OST_CableTrayRun', 'OST_ConduitRun',
    # drawn in a view (view-specific)
    'OST_FilledRegion', 'OST_MaskingRegion',
])

# parts of other elements: Revit keeps them on the workset of the element
# they belong to (the railing, stair or curtain wall) and locks their own
# workset, so they are never listed, counted or offered to filters
LOCKED_BICS = [
    'OST_StairsRailingBaluster', 'OST_RailingTopRail', 'OST_RailingHandRail',
    'OST_RailingSupport', 'OST_RailingTermination', 'OST_RailingSystemTopRail',
    'OST_RailingSystemHandRail', 'OST_RailingSystemSupport', 'OST_RailingSystemTermination',
    'OST_StairsRuns', 'OST_StairsLandings', 'OST_StairsSupports',
    'OST_CurtainWallPanels', 'OST_CurtainWallMullions',
    'OST_CurtainGridsWall', 'OST_CurtainGridsRoof', 'OST_CurtainGridsSystem',
    'OST_CurtainGridsCurtaSystem', 'OST_SitePropertyLineSegment',
]
SKIP_BICS.update(LOCKED_BICS)


def locked_category_ids():
    """Ids (ints) of the LOCKED_BICS categories."""
    out = set()
    for name in LOCKED_BICS:
        bic = getattr(BuiltInCategory, name, None)
        if bic is not None:
            out.add(int(bic))
    return out


def _skipped_chain(cat):
    """(top category, True when it or any parent is skipped)."""
    node = cat
    while True:
        if bic_name(node) in SKIP_BICS:
            return node, True
        if node.Parent is None:
            return node, False
        node = node.Parent

STRUCT_WORDS = ('Structural', 'Rebar', 'AreaRein', 'PathRein', 'FabricArea',
                'FabricReinforcement', 'StructConnection', 'Truss', 'Coupler',
                'Joist', 'FoundationSlab')
MEP_WORDS = ('Duct', 'Pipe', 'Conduit', 'CableTray', 'Sprinkler', 'Mechanical',
             'Electrical', 'Plumbing', 'Lighting', 'Fire', 'Communication',
             'Data', 'Security', 'NurseCall', 'Telephone', 'Fabrication',
             'AirTerminal', 'Wire', 'Switch', 'MEP', 'HVAC', 'Plumbing')

DISCIPLINES = ['Architecture', 'Structure', 'MEP', 'Datums & Links']


def bic_name(category):
    try:
        bic = category.BuiltInCategory
        if bic != BuiltInCategory.INVALID:
            return str(bic)
    except Exception:
        pass
    try:
        value = common.eid_int(category.Id)
        return str(Enum.ToObject(BuiltInCategory, value))
    except Exception:
        return ''


def discipline_of(bic):
    if bic in DATUM_BICS:
        return 'Datums & Links'
    name = bic.replace('OST_', '')
    for word in STRUCT_WORDS:
        if word in name:
            return 'Structure'
    for word in MEP_WORDS:
        if word in name:
            return 'MEP'
    return 'Architecture'


class CategoryInfo(object):
    def __init__(self, category):
        self.id = common.eid_int(category.Id)
        self.key = str(self.id)
        self.name = category.Name
        self.bic = bic_name(category)
        self.discipline = discipline_of(self.bic)
        self.category = category


def mappable_categories(doc):
    out = {}
    extras = set(EXTRA_BICS)
    for cat in doc.Settings.Categories:
        try:
            if cat.Parent is not None:
                continue
            # imported CAD files (one category per DWG) have non built-in ids
            if common.eid_int(cat.Id) > 0:
                continue
            bic = bic_name(cat)
            if not bic or bic in SKIP_BICS:
                continue
            if cat.CategoryType == CategoryType.Model or bic in extras:
                if cat.Name.startswith('<'):
                    continue
                info = CategoryInfo(cat)
                out[info.key] = info
        except Exception:
            continue
    return out


def category_counts(doc, categories):
    counts = {}
    for key, info in categories.items():
        try:
            counts[key] = FilteredElementCollector(doc).OfCategoryId(info.category.Id) \
                .WhereElementIsNotElementType().GetElementCount()
        except Exception:
            counts[key] = 0
    return counts


def is_mappable_element(doc, el):
    """Elements whose workset the user can choose (no views, annotations,
    types or sub-components)."""
    try:
        if el is None or el.ViewSpecific or el.Category is None:
            return False
        # sketch lines and other Revit-internal subcategories: "<Sketch>", ...
        cat = el.Category
        if cat.Name.startswith('<'):
            return False
        top, skipped = _skipped_chain(cat)
        if skipped:
            return False
        bic = bic_name(top)
        if top.CategoryType != CategoryType.Model and bic not in DATUM_BICS:
            return False
        ws = doc.GetWorksetTable().GetWorkset(el.WorksetId)
        if ws is None or ws.Kind != WorksetKind.UserWorkset:
            return False
        return True
    except Exception:
        return False


def category_listable(cat, cache):
    """Same category rule as is_mappable_element, decided once per category
    (cache: {category id: bool}). Sketch lines ("<Stair/Ramp Sketch: ...>"),
    annotations and other Revit internals are not listed."""
    if cat is None:
        return False
    key = common.eid_int(cat.Id)
    ok = cache.get(key)
    if ok is None:
        ok = False
        try:
            if not cat.Name.startswith('<'):
                top, skipped = _skipped_chain(cat)
                bic = bic_name(top)
                ok = not skipped and (top.CategoryType == CategoryType.Model
                                      or bic in DATUM_BICS)
        except Exception:
            ok = False
        cache[key] = ok
    return ok


_LISTABLE = {}


def listable_filter(doc):
    """A Revit filter for every category (and sub-category, like line styles)
    that category_listable accepts, so a collector does the work. Kept per
    model until its categories change (it takes a second to build)."""
    try:
        key = (common.doc_key(doc), doc.Settings.Categories.Size)
    except Exception:
        key = None
    hit = _LISTABLE.get(key) if key is not None else None
    if hit is not None:
        return hit
    flt = _build_listable_filter(doc)
    if key is not None:
        if len(_LISTABLE) > 8:
            _LISTABLE.clear()
        _LISTABLE[key] = flt
    return flt


def _build_listable_filter(doc):
    from System.Collections.Generic import List
    from Autodesk.Revit.DB import ElementId, ElementMulticategoryFilter
    cache, ids = {}, []
    stack = list(doc.Settings.Categories)
    while stack:
        cat = stack.pop()
        try:
            if category_listable(cat, cache):
                ids.append(cat.Id)
            stack.extend(list(cat.SubCategories))
        except Exception:
            continue
    return ElementMulticategoryFilter(List[ElementId](ids)) if ids else None


def partition_param(el):
    try:
        param = el.get_Parameter(BuiltInParameter.ELEM_PARTITION_PARAM)
        if param is not None and not param.IsReadOnly:
            return param
    except Exception:
        pass
    return None


# --------------------------------------------------------------------------
# Auto-mapping
# --------------------------------------------------------------------------
def learn_from_model(doc, categories, counts, progress=None):
    """For every used category, the workset most of its elements are on.
    {cat: (ws_id, percent)}"""
    proposals = {}
    uids = set(w.Id.IntegerValue for w in user_worksets(doc))
    used = [k for k in categories if counts.get(k, 0) > 0]
    for index, key in enumerate(used):
        if progress:
            progress(index, len(used))
        tally = {}
        total = 0
        try:
            collector = FilteredElementCollector(doc).OfCategoryId(categories[key].category.Id) \
                .WhereElementIsNotElementType()
            for el in collector:
                if el.ViewSpecific:
                    continue
                ws = el.WorksetId.IntegerValue
                tally[ws] = tally.get(ws, 0) + 1
                total += 1
        except Exception:
            continue
        tally = dict((ws, n) for ws, n in tally.items() if ws in uids)
        if not tally or total == 0:
            continue
        best = max(tally.items(), key=lambda item: item[1])
        proposals[key] = (best[0], int(round(100.0 * best[1] / total)))
    return proposals


# Name matching -----------------------------------------------------------
# Words and abbreviations people use in workset names, per category.
# A word listed under two categories gives no suggestion on its own (a tie).
ABBREVIATIONS = {
    # ---- architecture ------------------------------------------------
    'OST_Walls': ['wall', 'walls', 'wal', 'wl', 'wll', 'wls', 'wlls', 'partition', 'blockwork', 'block',
                  'blk', 'masonry', 'msn', 'brick', 'brk', 'drywall', 'gyp', 'gypsum'],
    'OST_Doors': ['door', 'doors', 'dor', 'dr', 'drs', 'dors', 'doo', 'dore', 'dwr', 'dooor', 'entrance',
                  'gate', 'gat', 'shutter', 'rollershutter'],
    'OST_Windows': ['window', 'windows', 'win', 'wn', 'wnd', 'wdw', 'wind', 'wins', 'wndw', 'wds', 'wdo',
                    'wi', 'skylight', 'louver', 'louvre', 'lvr'],
    'OST_Floors': ['floor', 'floors', 'flr', 'flrs', 'fl', 'flo', 'slab', 'slabs', 'slb', 'sb', 'sl',
                   'flooring', 'screed', 'scr', 'topping', 'tiling', 'tile', 'pavement', 'paving', 'deck'],
    'OST_Ceilings': ['ceiling', 'ceilings', 'clg', 'clgs', 'ceil', 'cei', 'cln', 'soffit', 'sof',
                     'suspended', 'falseceiling', 'fc', 'gypsumceiling', 'acoustic'],
    'OST_Roofs': ['roof', 'roofs', 'rf', 'rof', 'roofing', 'rfg', 'canopy', 'cnp', 'pergola'],
    'OST_RoofSoffit': ['soffit', 'sof', 'roof', 'rf', 'eave'],
    'OST_Fascia': ['fascia', 'fas', 'roof', 'rf'],
    'OST_Gutter': ['gutter', 'gut', 'gtr', 'roof', 'rf', 'drainage'],
    'OST_EdgeSlab': ['slabedge', 'edge', 'edg', 'slab', 'slb'],
    'OST_Cornices': ['sweep', 'swp', 'cornice', 'crn', 'moulding', 'molding', 'skirting', 'skt'],
    'OST_Reveals': ['reveal', 'rvl', 'groove'],
    'OST_Columns': ['column', 'columns', 'col', 'cols', 'clm', 'clms', 'clmn', 'clmns', 'pillar',
                    'pilaster', 'archcolumn'],
    'OST_Stairs': ['stair', 'stairs', 'stairway', 'staircase', 'stc', 'stcs', 'sta', 'strs', 'step',
                   'steps', 'flight', 'landing', 'ldg'],
    'OST_StairsRuns': ['stair', 'run', 'flight'],
    'OST_StairsLandings': ['stair', 'landing', 'ldg'],
    'OST_StairsSupports': ['stair', 'stringer', 'support'],
    'OST_StairsRailing': ['railing', 'railings', 'rail', 'rails', 'rlg', 'rlgs', 'rl', 'handrail', 'hr',
                          'hrl', 'balustrade', 'bal', 'baluster', 'guardrail', 'barrier', 'fence',
                          'fencing'],
    'OST_Railings': ['railing', 'railings', 'rail', 'rlg', 'handrail', 'hr', 'balustrade', 'guardrail'],
    'OST_Ramps': ['ramp', 'ramps', 'rmp', 'rp', 'slope'],
    'OST_CurtaSystem': ['curtain', 'cw', 'cwall', 'facade', 'fcd', 'fac', 'glazing', 'glz', 'cladding',
                        'clad', 'envelope', 'env', 'curtainsystem', 'cs'],
    'OST_CurtainWallPanels': ['curtain', 'cw', 'cwall', 'cwp', 'panel', 'pnl', 'facade', 'fcd', 'fac',
                              'glazing', 'glz', 'glass', 'gls', 'cladding', 'clad', 'envelope', 'env',
                              'storefront', 'sf'],
    'OST_CurtainWallMullions': ['curtain', 'cw', 'cwall', 'cwm', 'facade', 'fcd', 'fac', 'mullion',
                                'mullions', 'mull', 'mul', 'mln', 'glazing', 'glz', 'cladding', 'clad',
                                'envelope', 'env', 'frame'],
    'OST_Furniture': ['furniture', 'furn', 'fur', 'frn', 'fn', 'ffe', 'ff', 'ffande', 'loose', 'chair',
                      'table', 'desk', 'sofa', 'bed'],
    'OST_FurnitureSystems': ['furniture', 'furn', 'fur', 'frn', 'ffe', 'workstation', 'wks'],
    'OST_Casework': ['casework', 'cwk', 'csw', 'case', 'joinery', 'jnr', 'join', 'millwork', 'mlw',
                     'cabinet', 'cabinets', 'cab', 'cabs', 'kitchen', 'ktn', 'kit', 'wardrobe', 'counter',
                     'vanity'],
    'OST_GenericModel': ['generic', 'gen', 'gm', 'gnr', 'gmodel', 'genericmodel', 'misc', 'miscellaneous',
                         'other', 'others', 'general'],
    'OST_Mass': ['mass', 'massing', 'mas', 'ms', 'volume', 'envelope', 'concept'],
    'OST_Toposolid': ['topo', 'toposolid', 'topography', 'terrain', 'ter', 'site', 'ground', 'land',
                      'earth'],
    'OST_Topography': ['topo', 'topography', 'terrain', 'ter', 'site', 'ground', 'land'],
    'OST_Site': ['site', 'ste', 'landscape', 'hardscape'],
    'OST_Hardscape': ['hardscape', 'hardscaping', 'hsc', 'paving', 'pav', 'site', 'landscape'],
    'OST_Roads': ['road', 'roads', 'rd', 'street', 'carriageway', 'paving', 'site'],
    'OST_Parking': ['parking', 'park', 'prk', 'pkg', 'car', 'carpark', 'garage'],
    'OST_Planting': ['planting', 'plant', 'plants', 'pln', 'plt', 'landscape', 'landscaping', 'lsc', 'lnd',
                     'softscape', 'trees', 'tree', 'green', 'greenery', 'vegetation'],
    'OST_Entourage': ['entourage', 'ent', 'ntg', 'people', 'person', 'vehicle', 'vehicles', 'car', 'rpc'],
    'OST_SpecialityEquipment': ['specialty', 'speciality', 'spec', 'spc', 'equipment', 'eqp', 'eqpt',
                                'equip', 'eq', 'appliance', 'appliances', 'fixtures', 'accessories'],
    'OST_FoodServiceEquipment': ['food', 'kitchen', 'ktn', 'catering', 'fse', 'equipment', 'eqp'],
    'OST_MedicalEquipment': ['medical', 'med', 'hospital', 'clinic', 'equipment', 'eqp'],
    'OST_Signage': ['signage', 'sign', 'signs', 'sgn', 'wayfinding'],
    'OST_VerticalCirculation': ['vertical', 'circulation', 'lift', 'lifts', 'elevator', 'elevators',
                                'elev', 'escalator', 'esc', 'vc', 'vtc'],
    'OST_ShaftOpening': ['shaft', 'shafts', 'shf', 'opening', 'openings', 'opn', 'op', 'void', 'voids',
                         'hole', 'cutout', 'penetration'],
    'OST_Rooms': ['room', 'rooms', 'rm', 'rms', 'space', 'program', 'programme'],
    'OST_MEPSpaces': ['space', 'spaces', 'spc', 'zone', 'mep', 'hvac'],
    'OST_Lines': ['line', 'lines', 'ln', 'lns', 'modelline', 'ml', 'sketch'],
    'OST_Parts': ['part', 'parts', 'prt', 'layer', 'layers'],
    'OST_Assemblies': ['assembly', 'assemblies', 'asm', 'assy', 'prefab'],
    'OST_TemporaryStructure': ['temporary', 'temp', 'tmp', 'formwork', 'scaffold', 'scaffolding',
                               'shoring'],
    'OST_ExpansionJoints': ['expansion', 'joint', 'joints', 'ej', 'movement'],
    'OST_AudioVisualDevices': ['audio', 'visual', 'av', 'audiovisual', 'speaker', 'screen', 'projector'],
    'OST_Coordination_Model': ['coordination', 'coord', 'nwc', 'nwd', 'navisworks', 'link', 'links'],
    # ---- structure ---------------------------------------------------
    'OST_StructuralColumns': ['column', 'columns', 'col', 'cols', 'clm', 'clms', 'clmn', 'clmns', 'sc',
                              'scol', 'strcol', 'pier', 'post', 'stanchion'],
    'OST_StructuralFraming': ['beam', 'beams', 'bm', 'bms', 'bem', 'beem', 'framing', 'frm', 'fram',
                              'frame', 'frames', 'girder', 'girders', 'gdr', 'purlin', 'purlins', 'prl',
                              'bracing', 'brace', 'braces', 'brc', 'joist', 'joists', 'jst', 'lintel',
                              'lintels', 'lnt', 'rafter', 'rafters', 'truss', 'member', 'members'],
    'OST_StructuralFoundation': ['foundation', 'foundations', 'fdn', 'fdns', 'fnd', 'fnds', 'fdtn', 'fndn',
                                 'found', 'fou', 'footing', 'footings', 'ftg', 'ftgs', 'fting', 'raft',
                                 'pile', 'piles', 'pilecap', 'pilecaps', 'pc', 'mat', 'isolated', 'strip',
                                 'substructure', 'sub', 'basement', 'tiebeam', 'tb', 'grade', 'gradebeam'],
    'OST_StructuralTruss': ['truss', 'trusses', 'trs', 'tr'],
    'OST_StructuralStiffener': ['stiffener', 'stiffeners', 'stf', 'plate'],
    'OST_StructConnections': ['connection', 'connections', 'conn', 'cnx', 'steel', 'stl', 'plate', 'bolt'],
    'OST_StructuralFramingSystem': ['beamsystem', 'framing', 'joist'],
    'OST_Rebar': ['rebar', 'rebars', 'rbr', 'reinforcement', 'reinf', 'rft', 'rnf', 'rein', 'bar', 'bars',
                  'stirrup', 'stirrups'],
    'OST_AreaRein': ['rebar', 'reinforcement', 'reinf', 'rft', 'rnf', 'rein', 'area'],
    'OST_PathRein': ['rebar', 'reinforcement', 'reinf', 'rft', 'rnf', 'rein', 'path'],
    'OST_FabricAreas': ['rebar', 'reinforcement', 'reinf', 'rft', 'fabric', 'mesh'],
    'OST_FabricReinforcement': ['rebar', 'reinforcement', 'reinf', 'rft', 'fabric', 'mesh'],
    'OST_Coupler': ['coupler', 'couplers', 'cpl', 'rebar'],
    # ---- MEP: mechanical / HVAC --------------------------------------
    'OST_MechanicalEquipment': ['mechanical', 'mech', 'mec', 'mch', 'me', 'hvac', 'equipment', 'eqp',
                                'eqpt', 'equip', 'ahu', 'fcu', 'chiller', 'pump', 'pumps', 'boiler', 'fan',
                                'fans', 'vrf', 'vrv'],
    'OST_MechanicalControlDevices': ['control', 'controls', 'ctrl', 'thermostat', 'sensor', 'bms', 'mech'],
    'OST_DuctCurves': ['duct', 'ducts', 'dct', 'dcts', 'du', 'ductwork', 'hvac', 'air', 'supply', 'return',
                       'exhaust', 'fresh', 'sa', 'ra', 'ea', 'oa'],
    'OST_DuctFitting': ['duct', 'dct', 'ductwork', 'hvac', 'fitting', 'fittings', 'fit'],
    'OST_DuctAccessory': ['duct', 'dct', 'ductwork', 'hvac', 'accessory', 'accessories', 'acc', 'damper',
                          'dampers', 'dmp', 'vcd', 'fd'],
    'OST_DuctTerminal': ['duct', 'dct', 'hvac', 'diffuser', 'diffusers', 'dif', 'diff', 'grille',
                         'grilles', 'grl', 'terminal', 'terminals', 'term', 'air', 'register', 'louver',
                         'louvre', 'vent'],
    'OST_FlexDuctCurves': ['duct', 'dct', 'ductwork', 'hvac', 'flex', 'flexible'],
    'OST_DuctInsulations': ['insulation', 'ins', 'insul', 'duct', 'dct', 'lagging'],
    'OST_DuctLinings': ['lining', 'linings', 'duct', 'dct', 'liner'],
    'OST_PlaceHolderDucts': ['duct', 'dct', 'placeholder'],
    'OST_FabricationDuctwork': ['fabrication', 'fab', 'duct', 'dct', 'ductwork'],
    # ---- MEP: plumbing / fire ----------------------------------------
    'OST_PipeCurves': ['pipe', 'pipes', 'pp', 'pip', 'ppe', 'pipework', 'piping', 'plumbing', 'plumb',
                       'plb', 'plm', 'pl', 'drainage', 'drain', 'drn', 'water', 'wtr', 'hw', 'dcw', 'dhw',
                       'soil', 'waste', 'storm', 'rainwater', 'rwp', 'sanitary', 'san', 'gas', 'chw'],
    'OST_PipeFitting': ['pipe', 'pp', 'piping', 'pipework', 'plumbing', 'plb', 'fitting', 'fittings',
                        'fit', 'elbow', 'tee'],
    'OST_PipeAccessory': ['pipe', 'pp', 'piping', 'pipework', 'plumbing', 'plb', 'accessory',
                          'accessories', 'acc', 'valve', 'valves', 'vlv', 'vlvs', 'meter', 'strainer'],
    'OST_FlexPipeCurves': ['pipe', 'pp', 'piping', 'plumbing', 'flex', 'flexible'],
    'OST_PipeInsulations': ['insulation', 'ins', 'insul', 'pipe', 'pp', 'lagging'],
    'OST_PlaceHolderPipes': ['pipe', 'pp', 'placeholder'],
    'OST_FabricationPipework': ['fabrication', 'fab', 'pipe', 'pp', 'pipework'],
    'OST_PlumbingFixtures': ['plumbing', 'plumb', 'plb', 'plm', 'pl', 'sanitary', 'san', 'sani', 'fixture',
                             'fixtures', 'fxt', 'fx', 'wc', 'toilet', 'basin', 'sink', 'shower', 'urinal',
                             'bath', 'sanitaryware', 'ware'],
    'OST_PlumbingEquipment': ['plumbing', 'plumb', 'plb', 'equipment', 'eqp', 'heater', 'tank', 'pump'],
    'OST_Sprinklers': ['sprinkler', 'sprinklers', 'spr', 'sprk', 'sprl', 'spk', 'fire', 'fp', 'ff', 'fs',
                       'firefighting', 'fightingfire', 'suppression', 'fireprotection', 'ffs', 'fps'],
    'OST_FireProtection': ['fire', 'fireprotection', 'fp', 'ff', 'fps', 'firefighting', 'hydrant',
                           'extinguisher', 'hosereel'],
    # ---- MEP: electrical / low current -------------------------------
    'OST_LightingFixtures': ['lighting', 'light', 'lights', 'ltg', 'lgt', 'lgts', 'lt', 'lit', 'lum',
                             'luminaire', 'luminaires', 'lamp', 'lamps', 'downlight'],
    'OST_LightingDevices': ['lighting', 'light', 'ltg', 'lgt', 'switch', 'switches', 'swt', 'device',
                            'devices', 'dimmer', 'sensor'],
    'OST_ElectricalFixtures': ['electrical', 'elec', 'ele', 'el', 'elc', 'elect', 'power', 'pwr', 'socket',
                               'sockets', 'outlet', 'outlets', 'receptacle', 'receptacles', 'fixture',
                               'fixtures', 'small', 'smallpower'],
    'OST_ElectricalEquipment': ['electrical', 'elec', 'ele', 'el', 'elc', 'elect', 'power', 'pwr', 'panel',
                                'panels', 'pnl', 'db', 'dbs', 'mdb', 'smdb', 'switchboard', 'swb',
                                'switchgear', 'transformer', 'tx', 'generator', 'ups', 'mcc', 'equipment',
                                'eqp'],
    'OST_CableTray': ['cable', 'cables', 'cbl', 'tray', 'trays', 'ct', 'cbt', 'cabletray', 'containment',
                      'cont', 'ladder', 'trunking', 'trk'],
    'OST_CableTrayFitting': ['cable', 'cbl', 'tray', 'ct', 'cbt', 'cabletray', 'containment', 'cont',
                             'fitting', 'fittings', 'fit'],
    'OST_CableTrayRun': ['cable', 'tray', 'ct', 'cabletray', 'containment'],
    'OST_Conduit': ['conduit', 'conduits', 'cnd', 'cdt', 'cdts', 'cond', 'containment', 'cont'],
    'OST_ConduitFitting': ['conduit', 'cnd', 'cdt', 'cond', 'containment', 'cont', 'fitting', 'fittings',
                           'fit'],
    'OST_ConduitRun': ['conduit', 'cnd', 'cdt', 'containment'],
    'OST_FabricationContainment': ['fabrication', 'fab', 'containment', 'cont'],
    'OST_FabricationHangers': ['fabrication', 'fab', 'hanger', 'hangers', 'support', 'supports'],
    'OST_FireAlarmDevices': ['fire', 'alarm', 'alarms', 'fa', 'fas', 'fad', 'fda', 'detector', 'detectors',
                             'smoke', 'firealarm', 'callpoint', 'mcp'],
    'OST_CommunicationDevices': ['communication', 'communications', 'comm', 'comms', 'com', 'lc', 'elv',
                                 'lowcurrent', 'ict', 'it'],
    'OST_DataDevices': ['data', 'dat', 'it', 'ict', 'network', 'net', 'lan', 'elv', 'lc', 'lowcurrent'],
    'OST_SecurityDevices': ['security', 'sec', 'cctv', 'acs', 'access', 'accesscontrol', 'elv', 'lc',
                            'intruder', 'camera'],
    'OST_NurseCallDevices': ['nurse', 'nursecall', 'nc', 'call', 'elv', 'lc'],
    'OST_TelephoneDevices': ['telephone', 'tel', 'phone', 'telecom', 'tele', 'elv', 'lc'],
    'OST_ElectricalAnalyticalLoadType': ['load'],
    # ---- datums and links --------------------------------------------
    'OST_Grids': ['grid', 'grids', 'grd', 'grds', 'gr', 'gd', 'axis', 'axes', 'datum', 'datums', 'dtm',
                  'setout', 'setting'],
    'OST_Levels': ['level', 'levels', 'lvl', 'lvls', 'lev', 'lv', 'lvs', 'datum', 'datums', 'dtm',
                   'storey', 'story', 'floorlevel'],
    'OST_CLines': ['reference', 'ref', 'refs', 'rp', 'refplane', 'plane', 'planes', 'datum', 'datums',
                   'dtm'],
    'OST_VolumeOfInterest': ['scope', 'scopebox', 'scopeboxes', 'sbx', 'box', 'datum', 'datums', 'dtm'],
    'OST_RvtLinks': ['link', 'links', 'lnk', 'lnks', 'lk', 'rvt', 'linked', 'xref', 'consultant'],
}

# The short code a name pattern uses for a category ("BEC_DOR" style).
SHORT_CODES = {
    'OST_Walls': 'WAL', 'OST_Doors': 'DOR', 'OST_Windows': 'WIN', 'OST_Floors': 'FLR',
    'OST_Ceilings': 'CLG', 'OST_Roofs': 'ROF', 'OST_Columns': 'COL', 'OST_StructuralColumns': 'COL',
    'OST_StructuralFraming': 'BM', 'OST_StructuralFoundation': 'FDN', 'OST_Stairs': 'STR',
    'OST_StairsRailing': 'RLG', 'OST_Railings': 'RLG', 'OST_Ramps': 'RMP', 'OST_CurtaSystem': 'CW',
    'OST_CurtainWallPanels': 'CW', 'OST_CurtainWallMullions': 'MUL', 'OST_Furniture': 'FUR',
    'OST_FurnitureSystems': 'FUR', 'OST_Casework': 'CWK', 'OST_GenericModel': 'GM', 'OST_Mass': 'MAS',
    'OST_Toposolid': 'TOP', 'OST_Topography': 'TOP', 'OST_Site': 'SIT', 'OST_Parking': 'PRK',
    'OST_Planting': 'PLT', 'OST_Entourage': 'ENT', 'OST_SpecialityEquipment': 'SPE',
    'OST_PlumbingFixtures': 'PLB', 'OST_LightingFixtures': 'LTG', 'OST_LightingDevices': 'LTG',
    'OST_ElectricalFixtures': 'ELE', 'OST_ElectricalEquipment': 'ELE', 'OST_MechanicalEquipment': 'MEC',
    'OST_DuctCurves': 'DCT', 'OST_DuctFitting': 'DCT', 'OST_DuctAccessory': 'DCT', 'OST_DuctTerminal': 'DCT',
    'OST_FlexDuctCurves': 'DCT', 'OST_PipeCurves': 'PIP', 'OST_PipeFitting': 'PIP', 'OST_PipeAccessory': 'PIP',
    'OST_FlexPipeCurves': 'PIP', 'OST_Sprinklers': 'SPR', 'OST_CableTray': 'CT', 'OST_CableTrayFitting': 'CT',
    'OST_Conduit': 'CND', 'OST_ConduitFitting': 'CND', 'OST_FireAlarmDevices': 'FA', 'OST_Grids': 'GRD',
    'OST_Levels': 'LVL', 'OST_CLines': 'REF', 'OST_VolumeOfInterest': 'SCB', 'OST_RvtLinks': 'LNK',
    'OST_Rooms': 'RM', 'OST_ShaftOpening': 'SHF', 'OST_Rebar': 'RFT', 'OST_StructuralTruss': 'TRS',
    'OST_StructConnections': 'CON', 'OST_CommunicationDevices': 'COM', 'OST_DataDevices': 'DAT',
    'OST_SecurityDevices': 'SEC', 'OST_Signage': 'SGN', 'OST_Hardscape': 'HSC', 'OST_Lines': 'LN',
}

# words in a workset name that say which discipline it belongs to
DISCIPLINE_WORDS = {
    'Architecture': ['arc', 'arch', 'architecture', 'architectural', 'ar', 'archi', 'int', 'interior', 'finish', 'fin'],
    'Structure': ['str', 'st', 'stl', 'struct', 'structure', 'structural', 'conc', 'concrete', 'rc'],
    'MEP': ['mep', 'mech', 'elec', 'plumb', 'hvac', 'services', 'fp', 'me'],
}
# categories that belong to more than one discipline
SHARED_DISCIPLINES = {
    'OST_Floors': ('Architecture', 'Structure'),
    'OST_Walls': ('Architecture', 'Structure'),
    'OST_Stairs': ('Architecture', 'Structure'),
    'OST_Roofs': ('Architecture', 'Structure'),
    'OST_Ramps': ('Architecture', 'Structure'),
    'OST_GenericModel': ('Architecture', 'Structure', 'MEP'),
    'OST_Columns': ('Architecture',),
}


def _singular(word):
    if len(word) > 4 and word.endswith('ies'):
        return word[:-3] + 'y'
    if len(word) > 4 and word.endswith('s') and not word.endswith('ss'):
        return word[:-1]
    return word


def name_tokens(text):
    """'BES_STR_CLM' -> ['bes', 'str', 'clm']; 'FinishFloor' -> ['finish', 'floor']."""
    text = re.sub(r'([a-z])([A-Z])', r'\1 \2', text or '')
    text = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1 \2', text)      # 'BECDoors' -> 'BEC Doors'
    text = re.sub(r'([A-Za-z])([0-9])', r'\1 \2', text)
    out = []
    for word in re.split(r'[^A-Za-z0-9&]+', text.lower()):
        word = word.replace('&', '')
        if word:
            out.append(_singular(word))
    return out


def _norm(text):
    return ' '.join(name_tokens(text))


def _ws_discipline(tokens):
    found = set()
    for disc, words in DISCIPLINE_WORDS.items():
        if any(t in words for t in tokens):
            found.add(disc)
    return found


def _match(info, ws_tokens, ws_disc):
    """Score how well a workset name fits a category, with the reason.
    0 means no real match."""
    cat_words = set(name_tokens(info.name))
    keys = set(_singular(k) for k in ABBREVIATIONS.get(info.bic, []))
    score = 0.0
    why = None
    if ws_tokens and ws_tokens == name_tokens(info.name):
        return 5.0, 'same name'
    for token in ws_tokens:
        if len(token) >= 4 and token in cat_words and (token in keys or not keys):
            if score < 3:
                score, why = 3.0, '"{}" is in the name'.format(token)
        elif token in keys:
            # a known abbreviation is as clear as the full word ("BEC_DOR" = Doors);
            # two letters are vaguer, so they win only without competition
            value = 3.0 if len(token) >= 3 else 2.5
            if score < value:
                if len(token) <= 4:
                    why = '{} = {}'.format(token.upper(), info.name)
                else:
                    why = '"{}" fits {}'.format(token, info.name)
                score = value
    if not score:
        return 0, None
    allowed = SHARED_DISCIPLINES.get(info.bic, (info.discipline,))
    if ws_disc:
        if ws_disc & set(allowed):
            score += 0.5
        else:
            score -= 1.5
    return score, why


# --------------------------------------------------------------------------
# Types: a category can be split over several worksets by type
# --------------------------------------------------------------------------
TYPE_PREFIX = 't'


def type_key(type_id):
    return '{}{}'.format(TYPE_PREFIX, int(type_id))


def is_type_key(key):
    return str(key).startswith(TYPE_PREFIX)


def type_id_of(key):
    return int(str(key)[len(TYPE_PREFIX):])


WALL_FUNCTIONS = {0: 'Interior', 1: 'Exterior', 2: 'Foundation', 3: 'Retaining',
                  4: 'Soffit', 5: 'Core-shaft'}


class TypeInfo(object):
    def __init__(self, key, cat_key, family, name, function=''):
        self.key = key
        self.id = type_id_of(key)
        self.cat_key = cat_key
        self.family = family or ''
        self.name = name or ''
        self.label = u'{}: {}'.format(self.family, self.name) if self.family else self.name
        self.function = function
        self.count = 0
        self.concepts = set()


def _type_names(el_type):
    family = ''
    try:
        family = el_type.FamilyName or ''
    except Exception:
        pass
    name = ''
    try:
        p = el_type.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM)
        name = p.AsString() if p is not None else ''
    except Exception:
        pass
    if not name:
        try:
            name = el_type.Name
        except Exception:
            name = ''
    return family, name


def _type_function(el_type):
    """Wall function (Interior, Exterior, Retaining...), curtain walls and
    structural floors, read from the type itself."""
    words = []
    try:
        p = el_type.get_Parameter(BuiltInParameter.FUNCTION_PARAM)
        if p is not None and p.HasValue:
            words.append(WALL_FUNCTIONS.get(p.AsInteger(), ''))
    except Exception:
        pass
    try:
        if str(el_type.Kind) == 'Curtain':
            words.append('Curtain')
    except Exception:
        pass
    try:
        if el_type.IsFoundationSlab:
            words.append('Foundation')
    except Exception:
        pass
    return ' '.join(w for w in words if w)


def type_inventory(doc, categories, counts):
    """Types in use, per category: {cat_key: [TypeInfo, ...]} (most used
    first) and {type_key: TypeInfo}."""
    by_cat = {}
    by_key = {}
    for cat_key, info in categories.items():
        if not counts.get(cat_key):
            continue
        tally = {}
        try:
            collector = FilteredElementCollector(doc).OfCategoryId(info.category.Id) \
                .WhereElementIsNotElementType()
            for el in collector:
                try:
                    if el.ViewSpecific:
                        continue
                    tid = common.eid_int(el.GetTypeId())
                except Exception:
                    continue
                if tid > 0:
                    tally[tid] = tally.get(tid, 0) + 1
        except Exception:
            continue
        if len(tally) < 1:
            continue
        items = []
        for tid, n in tally.items():
            el_type = doc.GetElement(common.make_eid(tid))
            if el_type is None:
                continue
            family, name = _type_names(el_type)
            t = TypeInfo(type_key(tid), cat_key, family, name, _type_function(el_type))
            t.count = n
            t.concepts = type_concepts(info, t)
            items.append(t)
            by_key[t.key] = t
        items.sort(key=lambda t: (-t.count, t.label.lower()))
        by_cat[cat_key] = items
    return by_cat, by_key


# --------------------------------------------------------------------------
# Concepts: what a name means, whatever abbreviation it uses
# --------------------------------------------------------------------------
CONCEPTS = {
    'interior': ['int', 'interior', 'internal', 'inside', 'id', 'inner'],
    'exterior': ['ext', 'exterior', 'external', 'outside', 'outer'],
    'structure': ['str', 'stl', 'struct', 'structure', 'structural', 'rc', 'conc', 'concrete',
                  'shear', 'bearing', 'loadbearing', 'lb', 'reinforced'],
    'retaining': ['ret', 'retaining', 'retain', 'rtw', 'rw'],
    'foundation': ['fdn', 'fnd', 'fdtn', 'foundation', 'footing', 'ftg', 'raft', 'pile'],
    'finish': ['fin', 'finish', 'finishing', 'finishes', 'plaster', 'cladding', 'clad', 'tile',
               'tiling', 'paint', 'render', 'skim', 'stone', 'marble', 'granite', 'ceramic',
               'porcelain', 'screed', 'veneer', 'lining'],
    'partition': ['part', 'partition', 'prt', 'drywall', 'gyp', 'gypsum', 'stud', 'board'],
    'skirting': ['skirting', 'skirt', 'skt', 'baseboard', 'plinth'],
    'curtain': ['cw', 'curtain', 'glazing', 'glazed', 'glass', 'storefront', 'facade', 'fcd', 'mullion'],
    'masonry': ['blk', 'block', 'brick', 'masonry', 'cmu', 'aac', 'hollow'],
    'parapet': ['parapet', 'ppt'],
    'core': ['core', 'shaft'],
    'lift': ['lift', 'lifts', 'elevator', 'elev', 'lft'],
    'stair': ['stair', 'stairs', 'stairway', 'stairwell', 'staircase'],
    'soffit': ['soffit', 'sof'],
    'insulation': ['insulation', 'ins', 'insul', 'thermal'],
    'fire': ['fire', 'fr', 'firerated', 'rated'],
    'wet': ['wet', 'toilet', 'wc', 'bath', 'kitchen'],
}
_CONCEPT_OF = {}
for _concept, _words in CONCEPTS.items():
    for _w in _words:
        _CONCEPT_OF.setdefault(_w, _concept)
_FUZZY_WORDS = [w for w in _CONCEPT_OF if len(w) >= 5]

# concepts a category already implies (no penalty, no evidence)
CATEGORY_CONCEPTS = {
    'Structure': set(['structure']),
}


def _close_word(token):
    """Typo-tolerant lookup: 'srtking' -> 'skirting'."""
    if len(token) < 5:
        return None
    import difflib
    best = difflib.get_close_matches(token, _FUZZY_WORDS, n=1, cutoff=0.78)
    return best[0] if best else None


def concepts_of(tokens):
    found = set()
    for t in tokens:
        c = _CONCEPT_OF.get(t)
        if c is None:
            near = _close_word(t)
            c = _CONCEPT_OF.get(near) if near else None
        if c:
            found.add(c)
    return found


def type_concepts(cat_info, t):
    tokens = name_tokens(t.family) + name_tokens(t.name) + name_tokens(t.function)
    found = concepts_of(tokens)
    found |= CATEGORY_CONCEPTS.get(cat_info.discipline, set())
    return found


def _workset_profiles(doc):
    out = []
    for ws in user_worksets(doc):
        tokens = name_tokens(ws.Name)
        out.append({'id': ws.Id.IntegerValue, 'name': ws.Name, 'tokens': tokens,
                    'disc': _ws_discipline(tokens), 'concepts': concepts_of(tokens)})
    return out


def _implied(info):
    """Concepts the category itself carries: Structure categories mean
    structure, Curtain Panels mean curtain, and so on."""
    implied = set(CATEGORY_CONCEPTS.get(info.discipline, set()))
    try:
        implied |= concepts_of(name_tokens(info.name))
    except Exception:
        pass
    return implied


# --------------------------------------------------------------------------
# Naming patterns: suggest a new workset name the way this model names them
# --------------------------------------------------------------------------
DEFAULT_WS_NAMES = set(['workset1', 'shared levels and grids', 'imm_config'])
_SEPARATORS = ['_', '-', ' ', '.']


def _segments(name):
    return [s for s in re.split(r'[_\-\. ]+', name or '') if s]


def _case_of(text):
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return 'keep'
    if all(c.isupper() for c in letters):
        return 'upper'
    if all(c.islower() for c in letters):
        return 'lower'
    return 'title'


def _apply_case(text, case):
    if case == 'upper':
        return text.upper()
    if case == 'lower':
        return text.lower()
    if case == 'title':
        return ' '.join(w[:1].upper() + w[1:] for w in text.split(' '))
    return text


def _best_category(tokens, infos):
    """The category a workset name is about, or None."""
    best, best_score = None, 0.0
    disc = _ws_discipline(tokens)
    for info in infos:
        s, why = _match(info, tokens, disc)
        if s > best_score:
            best, best_score = info, s
    return best if best_score >= 2.5 else None


def _majority(values, default):
    counts = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    if not counts:
        return default
    return max(counts.items(), key=lambda kv: kv[1])[0]


def naming_pattern(names, categories):
    """What the existing workset names have in common:
    {'sep', 'prefix', 'disc_words': {discipline: word before the category},
     'disc_trail': {discipline: word after it}, 'disc_plural': {discipline: bool},
     'style': 'abbr'|'full', 'case', 'n'}
    e.g. DUMMY_COLUMN_STR, DUMMY_SLAB_STR -> Structure: "DUMMY" ... "STR", singular."""
    names = [n for n in names if n and n.strip().lower() not in DEFAULT_WS_NAMES]
    infos = list(categories.values())
    pattern = {'sep': ' ', 'prefix': '', 'disc_words': {}, 'disc_trail': {}, 'disc_plural': {},
               'style': 'full', 'case': 'title', 'n': len(names)}
    if not names:
        return pattern

    # separator
    seps = []
    for n in names:
        for s in _SEPARATORS:
            if s in n.strip():
                seps.append(s)
                break
    pattern['sep'] = _majority(seps, ' ')

    # what each name is about
    parsed = []
    for n in names:
        segs = _segments(n)
        info = _best_category(name_tokens(n), infos)
        parsed.append((n, segs, info))

    # project prefix: leading segments most names share, across disciplines
    prefix = []
    k = 1
    while True:
        heads = {}
        for n, segs, info in parsed:
            if len(segs) > k:
                key = tuple(s.lower() for s in segs[:k])
                heads.setdefault(key, []).append((segs[:k], info))
        if not heads:
            break
        key, items = max(heads.items(), key=lambda kv: len(kv[1]))
        discs = set(i.discipline for s, i in items if i is not None)
        if len(items) >= max(2, (len(parsed) + 1) // 2) and (len(discs) > 1 or len(items) == len(parsed)):
            prefix = items[0][0]
            k += 1
        else:
            break
    pattern['prefix'] = pattern['sep'].join(prefix)
    np = len(prefix)

    # discipline words ("STR", "ARC", "Dummy") and how categories are written
    by_disc, trail_disc, plural_disc = {}, {}, {}
    styles, cases = [], []
    for n, segs, info in parsed:
        if info is None:
            continue
        rest = segs[np:] if [s.lower() for s in segs[:np]] == [s.lower() for s in prefix] else segs
        if not rest:
            continue
        keys = set(_singular(x) for x in ABBREVIATIONS.get(info.bic, []))
        cat_words = set(name_tokens(info.name))
        cat_at = None
        for i, seg in enumerate(rest):
            toks = name_tokens(seg)
            if any(t in keys or (len(t) >= 4 and t in cat_words) for t in toks):
                cat_at = i
                break
        if cat_at is None:
            continue
        seg = rest[cat_at]
        toks = name_tokens(seg)
        full = any(len(t) >= 4 and t in cat_words for t in toks)
        styles.append('full' if full else 'abbr')
        cases.append(_case_of(seg))
        # the name's own discipline word wins over the category's
        # ("DUMMY_WALL_STR" is a structural workset though Walls are architectural)
        named = _ws_discipline(name_tokens(n))
        disc = list(named)[0] if len(named) == 1 else info.discipline
        by_disc.setdefault(disc, []).append(rest[0] if cat_at > 0 else None)
        trail_disc.setdefault(disc, []).append(rest[-1] if cat_at < len(rest) - 1 else None)
        # singular or plural, only where the category's own name tells
        # ("Columns" written COLUMN); Furniture says nothing either way
        raw = re.findall(r'[a-z]+', seg.lower())
        cat_raw = re.findall(r'[a-z]+', info.name.lower())
        if full and raw and cat_raw and cat_raw[-1].endswith('s') and not cat_raw[-1].endswith('ss'):
            plural_disc.setdefault(disc, []).append(raw[-1].endswith('s'))

    def common_word(words):
        real = [w for w in words if w]
        if len(real) < 2:
            return None
        word = _majority([w.lower() for w in real], None)
        hits = len([w for w in real if w.lower() == word])
        share = hits / float(len(words))
        # most of them, or a clear habit (3+ names) in a mixed set
        ok = share >= 0.6 or (hits >= 3 and share >= 0.4)
        return [w for w in real if w.lower() == word][0] if ok else None

    for disc, words in by_disc.items():
        word = common_word(words)
        if word:
            pattern['disc_words'][disc] = word
    for disc, words in trail_disc.items():
        word = common_word(words)
        if word:
            pattern['disc_trail'][disc] = word
    for disc, flags in plural_disc.items():
        if len(flags) >= 2:
            pattern['disc_plural'][disc] = _majority(flags, True)
    pattern['style'] = _majority(styles, 'full')
    pattern['case'] = _majority(cases, 'title')
    return pattern


def category_code(info):
    code = SHORT_CODES.get(info.bic)
    if code:
        return code
    for word in ABBREVIATIONS.get(info.bic, []):
        if 2 <= len(word) <= 4 and word not in name_tokens(info.name):
            return word.upper()
    return info.name


def suggest_new_workset_name(doc, cat_infos, filter_name='', is_category_filter=True):
    """(name, reason) for a new workset that would hold these categories,
    following the model's naming pattern."""
    names = [ws.Name for ws in user_worksets(doc)]
    infos = dict((i.key, i) for i in cat_infos)
    all_infos = mappable_categories(doc) if doc is not None else infos
    p = naming_pattern(names, all_infos)
    sep = p['sep']
    reasons = []

    discs = [i.discipline for i in cat_infos]
    disc = _majority(discs, None) if len(set(discs)) == 1 else None
    lead = p['disc_words'].get(disc) if disc else None
    trail = p['disc_trail'].get(disc) if disc else None

    # the part that says what it holds
    if is_category_filter and len(cat_infos) == 1:
        info = cat_infos[0]
        if p['style'] == 'abbr':
            core_part = category_code(info)
            reasons.append(u'short code {} for {}'.format(core_part, info.name))
        else:
            words = info.name.split()
            if lead or trail:
                # "STR" already says structural: Structural Foundations -> Foundation(s)
                all_disc = set(w for ws in DISCIPLINE_WORDS.values() for w in ws)
                kept = [w for w in words if w.lower() not in all_disc]
                words = kept or words
            plural = p['disc_plural'].get(disc)
            if plural is False and words[-1].lower().endswith('s'):
                words[-1] = _singular(words[-1].lower()) if words[-1].isalpha() else words[-1]
                reasons.append(u'singular names')
            core_part = u' '.join(words)
    else:
        core_part = filter_name or (cat_infos[0].name if cat_infos else 'New workset')
    core_part = _apply_case(core_part, p['case'])
    if sep != ' ':
        core_part = core_part.replace(' ', sep)

    parts = []
    if p['prefix']:
        parts.append(p['prefix'])
        reasons.append(u'the "{}{}" prefix'.format(p['prefix'], sep))
    if lead:
        parts.append(lead)
    parts.append(core_part)
    if trail:
        parts.append(trail)
    if lead or trail:
        shape = sep.join([x for x in (lead, u'...', trail) if x])
        reasons.append(u'"{}" like your other {} worksets'.format(shape, disc.lower()))
    name = sep.join(parts)

    taken = set(n.strip().lower() for n in names)
    base, n = name, 2
    while name.lower() in taken:
        name = u'{}{}{}'.format(base, sep, n)
        n += 1
    if reasons:
        reason = u'Follows your workset names: ' + u', '.join(reasons) + u'.'
    elif p['n'] < 2:
        reason = u'Too few worksets to see a naming pattern yet.'
    else:
        reason = u'No shared naming pattern found, so it uses the plain name.'
    return name, reason
