# -*- coding: utf-8 -*-
"""IMM update check. Started from startup.py.

Once a day, a background thread asks GitHub for the latest IMM-Tools release.
If it is newer than the VERSION file, Revit shows one prompt (on its idle
event, on the UI thread) offering to download and run the installer.
Everything is wrapped so that no failure (offline, blocked, bad JSON) ever
slows down or breaks Revit; the check just ends silently.

State (last check time, skipped version) lives in data/update_state.json inside
the extension folder, never beside a Revit model."""
import os
import re
import json
import time
import threading

REPO = 'sliver301/IMM-Tools'
DOWNLOADS = 'https://github.com/%s/releases/download/' % REPO
API = 'https://api.github.com/repos/%s/releases/latest' % REPO
CHECK_EVERY_S = 24 * 3600
TIMEOUT_MS = 5000

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_STATE = os.path.join(_ROOT, 'data', 'update_state.json')
_result = {'done': False, 'info': None, 'downloaded': False, 'file': None, 'error': ''}


def _vt(v):
    parts = re.findall(r'\d+', str(v or ''))
    return tuple(int(x) for x in parts[:3]) + (0,) * (3 - len(parts[:3]))


def current_version():
    try:
        with open(os.path.join(_ROOT, 'VERSION')) as f:
            return f.readline().strip()
    except Exception:
        return '0.0.0'


def _load():
    try:
        with open(_STATE) as f:
            return json.load(f)
    except Exception:
        return {}


def _save(st):
    try:
        d = os.path.dirname(_STATE)
        if not os.path.isdir(d):
            os.makedirs(d)
        with open(_STATE, 'w') as f:
            json.dump(st, f)
    except Exception:
        pass


def _http_get(url):
    import System
    from System.Net import WebRequest, ServicePointManager
    from System.IO import StreamReader
    try:
        ServicePointManager.SecurityProtocol = ServicePointManager.SecurityProtocol | System.Net.SecurityProtocolType.Tls12
    except Exception:
        pass
    req = WebRequest.Create(url)
    req.Timeout = TIMEOUT_MS
    req.ReadWriteTimeout = TIMEOUT_MS
    req.UserAgent = 'IMM-Tools-update-check'
    req.Accept = 'application/vnd.github+json'
    resp = req.GetResponse()
    try:
        rd = StreamReader(resp.GetResponseStream())
        try:
            return rd.ReadToEnd()
        finally:
            rd.Close()
    finally:
        resp.Close()


def _worker():
    try:
        st = _load()
        now = time.time()
        if now - float(st.get('last_check', 0) or 0) < CHECK_EVERY_S:
            return
        st['last_check'] = now
        _save(st)
        rel = json.loads(_http_get(API))
        tag = str(rel.get('tag_name', ''))
        if _vt(tag) <= _vt(current_version()):
            return
        if st.get('skipped') == tag:
            return
        url = name = None
        size = 0
        for a in rel.get('assets', []) or []:
            n = str(a.get('name', ''))
            if n.lower().startswith('imm-setup') and n.lower().endswith('.exe'):
                url = str(a.get('browser_download_url') or '')
                name = os.path.basename(n)
                size = int(a.get('size') or 0)
                break
        if not url or not url.lower().startswith(DOWNLOADS.lower()):
            return
        _result['info'] = {'tag': tag, 'url': url, 'name': name, 'size': size,
                           'page': 'https://github.com/%s/releases/latest' % REPO,
                           'notes': str(rel.get('body', '') or '')[:600]}
    except Exception:
        pass
    finally:
        _result['done'] = True


def _download(info):
    """Background thread: fetch the installer to the temp folder."""
    try:
        import tempfile
        from System.Net import WebClient
        dest = os.path.join(tempfile.gettempdir(), info['name'])
        wc = WebClient()
        wc.Headers.Add('User-Agent', 'IMM-Tools-update-check')
        wc.DownloadFile(info['url'], dest)
        if info['size'] and os.path.getsize(dest) != info['size']:
            raise Exception('the download is incomplete')
        _result['file'] = dest
    except Exception as e:
        _result['error'] = str(e)
    finally:
        _result['downloaded'] = True


def _prompt(info):
    """Ask the user. Returns True when the download was started."""
    from Autodesk.Revit.UI import (TaskDialog, TaskDialogCommandLinkId,
                                   TaskDialogCommonButtons, TaskDialogResult)
    td = TaskDialog('IMM Tools update')
    td.MainInstruction = 'IMM Tools %s is available (you have %s).' % (info['tag'], current_version())
    td.MainContent = info['notes']
    td.AddCommandLink(TaskDialogCommandLinkId.CommandLink1, 'Download and install',
                      'The installer waits until you close Revit, then updates IMM.')
    td.AddCommandLink(TaskDialogCommandLinkId.CommandLink2, 'Remind me later')
    td.AddCommandLink(TaskDialogCommandLinkId.CommandLink3, 'Skip this version')
    td.CommonButtons = TaskDialogCommonButtons.Close  # closing = remind me later
    r = td.Show()
    if r == TaskDialogResult.CommandLink3:
        st = _load()
        st['skipped'] = info['tag']
        _save(st)
    if r != TaskDialogResult.CommandLink1:
        return False
    t = threading.Thread(target=_download, args=(info,))
    t.daemon = True
    t.start()
    return True


def _finish(info):
    """Download ended: run the installer, or say why it could not."""
    from Autodesk.Revit.UI import TaskDialog
    try:
        if not _result['file']:
            raise Exception(_result['error'])
        from System.Diagnostics import Process, ProcessStartInfo
        psi = ProcessStartInfo(_result['file'], '-WaitForRevit')
        psi.UseShellExecute = True
        Process.Start(psi)
        TaskDialog.Show('IMM Tools update',
                        'The installer is running. Close every open Revit window and it will finish the update.')
    except Exception as e:
        TaskDialog.Show('IMM Tools update',
                        'Could not download or start the update (%s).\nGet it from:\n%s' % (e, info['page']))


def start(uiapp):
    """Call from startup.py with __revit__. Never raises."""
    try:
        from System import EventHandler
        from Autodesk.Revit.UI.Events import IdlingEventArgs
        t = threading.Thread(target=_worker)
        t.daemon = True
        t.start()
        holder = {}

        def on_idle(sender, args):
            try:
                if holder.get('downloading'):
                    if _result['downloaded']:
                        uiapp.Idling -= holder['h']
                        _finish(_result['info'])
                    return
                if not _result['done'] or holder.get('asked'):
                    return
                holder['asked'] = True
                if _result['info'] and _prompt(_result['info']):
                    holder['downloading'] = True
                else:
                    uiapp.Idling -= holder['h']
            except Exception:
                try:
                    uiapp.Idling -= holder['h']
                except Exception:
                    pass

        holder['h'] = EventHandler[IdlingEventArgs](on_idle)
        uiapp.Idling += holder['h']
    except Exception:
        pass
