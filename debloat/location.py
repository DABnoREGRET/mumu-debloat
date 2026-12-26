"""Standalone Virtual Location map window for MuMuPlayer. Python 3.8+, stdlib only.

  location.py [--root DIR] [-v INDEX] [--port PORT] [--no-browser]

Uses MuMuManager.exe (`control -v <idx> tool location -lon <lon> -lat <lat>`) in an
isolated Edge/Chrome app window. Closing the window shuts down both the browser process
and this server so zero CefViewWing.exe processes stay running inside MuMuNxDevice.exe.
"""
import argparse
import glob
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

class Stop(Exception):
    pass


def find_root(arg=None):
    c = [arg] if arg else []
    if not arg:
        here = os.path.dirname(os.path.abspath(__file__))
        c.append(os.path.normpath(os.path.join(here, '..', '..', '..')))
        if os.name == 'nt':
            import winreg
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                    try:
                        with winreg.OpenKey(hive, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\MuMuPlayerGlobal',
                                            0, winreg.KEY_READ | view) as k:
                            for name in ('InstallLocation', 'UninstallString', 'DisplayIcon'):
                                try:
                                    v = winreg.QueryValueEx(k, name)[0].strip('" ')
                                except OSError:
                                    continue
                                while v and not os.path.isdir(os.path.join(v, 'nx_main')) and os.path.dirname(v) != v:
                                    v = os.path.dirname(v)
                                c.append(v)
                    except OSError:
                        pass
        c += [r'C:\Program Files\Netease\MuMuPlayer', r'C:\Program Files\Netease\MuMuPlayerGlobal']
    for r in c:
        if r and os.path.isdir(os.path.join(r, 'nx_main')) and os.path.isdir(os.path.join(r, 'nx_device')):
            return os.path.abspath(r)
    raise Stop('MuMuPlayer not found%s. Pass its folder with --root.' % (' in ' + arg if arg else ''))

HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MuMu Virtual Location</title>
<link rel="stylesheet" href="https://unpkg.com/maplibre-gl@4.7.1/dist/maplibre-gl.css"
      onerror="this.onerror=null;this.href='https://cdn.jsdelivr.net/npm/maplibre-gl@4.7.1/dist/maplibre-gl.css'">
<style>
  :root {
    --bg: #12141a; --panel: #1a1d26; --panel2: #232733; --border: #2f3545;
    --text: #e6e9f2; --muted: #939bb0; --accent: #3b82f6; --accent-h: #2563eb;
    --ok: #22c55e; --err: #ef4444; --warn: #f59e0b;
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; height: 100%; background: var(--bg); color: var(--text);
    font: 13px/1.4 system-ui, -apple-system, Segoe UI, Roboto, sans-serif; overflow: hidden; }
  .app { display: flex; flex-direction: column; height: 100vh; }
  .topbar, .coordbar { display: flex; align-items: center; gap: 8px; padding: 8px 10px;
    background: var(--panel); border-bottom: 1px solid var(--border); flex-shrink: 0; }
  .coordbar { border-bottom: 0; border-top: 1px solid var(--border); flex-wrap: wrap; }
  .main { display: flex; flex: 1; min-height: 0; position: relative; }
  #map { flex: 1; background: #0e1015; }
  .sidebar { width: 250px; background: var(--panel); border-left: 1px solid var(--border);
    display: flex; flex-direction: column; flex-shrink: 0; }
  .sidebar-hd { padding: 8px 10px; font-weight: 600; font-size: 12px; color: var(--muted);
    text-transform: uppercase; letter-spacing: .04em; border-bottom: 1px solid var(--border);
    display: flex; justify-content: space-between; align-items: center; }
  .fav-list { flex: 1; overflow-y: auto; padding: 6px; }
  .fav-item { display: flex; align-items: center; justify-content: space-between; gap: 6px;
    padding: 7px 8px; border-radius: 6px; cursor: pointer; margin-bottom: 4px; background: var(--panel2); }
  .fav-item:hover { background: #2b3040; }
  .fav-meta { min-width: 0; flex: 1; }
  .fav-name { font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .fav-coords { font-size: 11px; color: var(--muted); }
  .fav-del { background: transparent; border: 0; color: var(--muted); cursor: pointer;
    padding: 2px 6px; border-radius: 4px; font-size: 14px; }
  .fav-del:hover { color: var(--err); background: rgba(239,68,68,.12); }
  .empty { color: var(--muted); font-size: 12px; padding: 10px; text-align: center; }
  select, input[type=text], input[type=number] {
    background: var(--panel2); color: var(--text); border: 1px solid var(--border);
    border-radius: 6px; padding: 5px 8px; font: inherit; outline: none; }
  select:focus, input:focus { border-color: var(--accent); }
  button { background: var(--panel2); color: var(--text); border: 1px solid var(--border);
    border-radius: 6px; padding: 5px 10px; font: inherit; cursor: pointer; }
  button:hover { background: #2b3040; }
  button.primary { background: var(--accent); border-color: var(--accent); color: #fff; font-weight: 500; }
  button.primary:hover { background: var(--accent-h); }
  button.active { border-color: var(--accent); color: #fff; background: rgba(59,130,246,.2); }
  .search-wrap { position: relative; flex: 1; max-width: 340px; }
  .search-wrap input { width: 100%; }
  .results { position: absolute; top: 100%; left: 0; right: 0; z-index: 1000;
    background: var(--panel); border: 1px solid var(--border); border-radius: 6px;
    margin-top: 4px; max-height: 240px; overflow-y: auto; display: none; box-shadow: 0 8px 24px rgba(0,0,0,.45); }
  .results.open { display: block; }
  .res-item { padding: 7px 9px; cursor: pointer; border-bottom: 1px solid var(--border); }
  .res-item:last-child { border-bottom: 0; }
  .res-item:hover { background: var(--panel2); }
  .res-coords { font-size: 11px; color: var(--muted); }
  label.chk { display: flex; align-items: center; gap: 5px; color: var(--muted); cursor: pointer; user-select: none; }
  .coord-field { display: flex; align-items: center; gap: 4px; }
  .coord-field span { color: var(--muted); font-size: 12px; }
  .coord-field input { width: 125px; }
  .status { margin-left: auto; font-size: 12px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 300px; }
  .status.ok { color: var(--ok); }
  .status.err { color: var(--err); }
  .status.warn { color: var(--warn); }
  .addr { padding: 4px 10px; background: var(--panel); border-top: 1px solid var(--border);
    font-size: 12px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .sidebar.hidden { display: none; }
  .maplibregl-ctrl-attrib { font-size: 10px !important; background: rgba(18,20,26,.75) !important; color: #b6bdcf !important; }
  .maplibregl-ctrl-attrib a { color: #8ab4f8 !important; }
</style>
</head>
<body>
<div class="app">
  <div class="topbar">
    <select id="vmSel" title="Target VM"></select>
    <button id="refreshBtn" title="Refresh VM list">Refresh</button>
    <div class="search-wrap">
      <input id="searchBox" type="text" placeholder="Search place or paste lat, lon...">
      <div id="results" class="results"></div>
    </div>
    <button id="searchBtn">Search</button>
    <button id="layerRoad" class="active">Map</button>
    <button id="layerSat">Satellite</button>
    <button id="favToggle" class="active" title="Toggle favorites sidebar">Saved</button>
  </div>
  <div class="main">
    <div id="map"></div>
    <aside id="sidebar" class="sidebar">
      <div class="sidebar-hd">
        <span>Saved Locations</span>
        <span id="favCount">0</span>
      </div>
      <div id="favList" class="fav-list"></div>
    </aside>
  </div>
  <div id="addr" class="addr">Click the map or drag the pin to pick a location.</div>
  <div class="coordbar">
    <div class="coord-field"><span>Lat</span><input id="latIn" type="text" inputmode="decimal"></div>
    <div class="coord-field"><span>Lon</span><input id="lonIn" type="text" inputmode="decimal"></div>
    <label class="chk"><input id="saveDef" type="checkbox">Save as VM default</label>
    <button id="applyBtn" class="primary">Apply Location</button>
    <button id="saveFavBtn">Save Favorite</button>
    <span id="status" class="status">Ready</span>
  </div>
</div>
<script>
(function() {
  var s = document.createElement('script');
  s.src = 'https://unpkg.com/maplibre-gl@4.7.1/dist/maplibre-gl.js';
  s.onload = init;
  s.onerror = function() {
    var s2 = document.createElement('script');
    s2.src = 'https://cdn.jsdelivr.net/npm/maplibre-gl@4.7.1/dist/maplibre-gl.js';
    s2.onload = init;
    s2.onerror = function() { setStatus('Failed to load MapLibre GL map library (offline?)', 'err'); };
    document.head.appendChild(s2);
  };
  document.head.appendChild(s);
})();

var STYLE_ROAD = 'https://tiles.openfreemap.org/styles/liberty';
var STYLE_SAT = {
  version: 8,
  sources: {
    esri: {
      type: 'raster',
      tiles: ['https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'],
      tileSize: 256,
      maxzoom: 19,
      attribution: 'Tiles &copy; Esri'
    }
  },
  layers: [{id: 'esri-sat', type: 'raster', source: 'esri'}]
};
var map, marker, currentStyle = 'road';
var vms = [], saved = [], currentAddr = '', initialVm = __INIT_VM__;

function $(id) { return document.getElementById(id); }
function setStatus(msg, cls) {
  var el = $('status');
  el.textContent = msg;
  el.className = 'status' + (cls ? ' ' + cls : '');
}
function fmt(n) { return Number(n).toFixed(6); }

function parsePair(text) {
  var m = String(text || '').trim().match(/^(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)$/);
  if (!m) return null;
  var lat = parseFloat(m[1]), lon = parseFloat(m[2]);
  if (lat >= -90 && lat <= 90 && lon >= -180 && lon <= 180) return {lat: lat, lon: lon};
  return null;
}

function setPoint(lat, lon, pan, doRev) {
  lat = Math.max(-90, Math.min(90, Number(lat)));
  lon = Math.max(-180, Math.min(180, Number(lon)));
  if (isNaN(lat) || isNaN(lon)) return;
  $('latIn').value = fmt(lat);
  $('lonIn').value = fmt(lon);
  if (map) {
    if (!marker) {
      marker = new maplibregl.Marker({draggable: true, color: '#3b82f6'})
        .setLngLat([lon, lat])
        .addTo(map);
      marker.on('dragend', function() {
        var p = marker.getLngLat();
        setPoint(p.lat, p.lng, false, true);
      });
    } else {
      marker.setLngLat([lon, lat]);
    }
    if (pan) map.jumpTo({center: [lon, lat], zoom: Math.max(map.getZoom(), 14)});
  }
  if (doRev) reverseGeocode(lat, lon);
}

var revTimer = null;
function reverseGeocode(lat, lon) {
  clearTimeout(revTimer);
  revTimer = setTimeout(function() {
    fetch('/api/reverse?lat=' + encodeURIComponent(lat) + '&lon=' + encodeURIComponent(lon))
      .then(function(r) { return r.json(); })
      .then(function(d) {
        if (d.display_name) {
          currentAddr = d.display_name;
          $('addr').textContent = d.display_name;
        }
      }).catch(function() {});
  }, 300);
}

function doSearch() {
  var q = $('searchBox').value.trim();
  if (!q) return;
  var pair = parsePair(q);
  if (pair) {
    $('results').classList.remove('open');
    setPoint(pair.lat, pair.lon, true, true);
    setStatus('Moved pin to coordinates', 'ok');
    return;
  }
  setStatus('Searching...');
  fetch('/api/search?q=' + encodeURIComponent(q))
    .then(function(r) { return r.json(); })
    .then(function(d) {
      var box = $('results');
      box.innerHTML = '';
      if (d.error) { setStatus(d.error, 'err'); return; }
      var items = d.results || [];
      if (!items.length) { setStatus('No results found', 'warn'); box.classList.remove('open'); return; }
      items.forEach(function(it) {
        var div = document.createElement('div');
        div.className = 'res-item';
        div.innerHTML = '<div></div><div class="res-coords"></div>';
        div.children[0].textContent = it.display_name;
        div.children[1].textContent = fmt(it.lat) + ', ' + fmt(it.lon);
        div.onclick = function() {
          box.classList.remove('open');
          currentAddr = it.display_name;
          $('addr').textContent = it.display_name;
          setPoint(it.lat, it.lon, true, false);
          setStatus('Selected search result', 'ok');
        };
        box.appendChild(div);
      });
      box.classList.add('open');
      setStatus(items.length + ' result(s)', '');
    })
    .catch(function(e) { setStatus('Search failed: ' + e, 'err'); });
}

function renderFavs() {
  var list = $('favList');
  $('favCount').textContent = saved.length;
  list.innerHTML = '';
  if (!saved.length) {
    list.innerHTML = '<div class="empty">No saved locations yet.</div>';
    return;
  }
  saved.forEach(function(it, idx) {
    var row = document.createElement('div');
    row.className = 'fav-item';
    var meta = document.createElement('div');
    meta.className = 'fav-meta';
    var nm = document.createElement('div');
    nm.className = 'fav-name';
    nm.textContent = it.name;
    var co = document.createElement('div');
    co.className = 'fav-coords';
    co.textContent = fmt(it.lat) + ', ' + fmt(it.lon);
    meta.appendChild(nm);
    meta.appendChild(co);
    meta.onclick = function() {
      currentAddr = it.name;
      $('addr').textContent = it.name;
      setPoint(it.lat, it.lon, true, false);
      setStatus('Loaded: ' + it.name, '');
    };
    var del = document.createElement('button');
    del.className = 'fav-del';
    del.textContent = '\u00d7';
    del.title = 'Delete favorite';
    del.onclick = function(ev) {
      ev.stopPropagation();
      fetch('/api/saved', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({action: 'delete', index: idx})
      }).then(function(r) { return r.json(); }).then(function(d) {
        if (d.saved) { saved = d.saved; renderFavs(); }
      });
    };
    row.appendChild(meta);
    row.appendChild(del);
    list.appendChild(row);
  });
}

function loadVms(pickInitial) {
  fetch('/api/vms').then(function(r) { return r.json(); }).then(function(d) {
    vms = d.vms || [];
    saved = d.saved || [];
    renderFavs();
    var sel = $('vmSel');
    var prev = sel.value;
    sel.innerHTML = '';
    if (!vms.length) {
      var o = document.createElement('option');
      o.value = ''; o.textContent = 'No VMs found';
      sel.appendChild(o);
      setStatus('No VMs found', 'warn');
      return;
    }
    vms.forEach(function(v) {
      var o = document.createElement('option');
      o.value = v.index;
      o.textContent = '[' + v.index + '] ' + v.name + (v.running ? ' (Running)' : ' (Stopped)');
      sel.appendChild(o);
    });
    if (vms.length > 1) {
      var all = document.createElement('option');
      all.value = 'all';
      all.textContent = 'All running VMs';
      sel.appendChild(all);
    }
    if (pickInitial && initialVm !== '' && vms.some(function(v) { return v.index === initialVm; })) {
      sel.value = initialVm;
    } else if (prev && (prev === 'all' || vms.some(function(v) { return v.index === prev; }))) {
      sel.value = prev;
    } else {
      var run = vms.find(function(v) { return v.running; }) || vms[0];
      sel.value = run.index;
    }
    if (pickInitial) {
      var cur = vms.find(function(v) { return v.index === sel.value; }) || vms[0];
      setPoint(cur.lat != null ? cur.lat : 21.033333, cur.lon != null ? cur.lon : 105.85, true, false);
    }
    var runningCount = vms.filter(function(v) { return v.running; }).length;
    setStatus(runningCount ? (runningCount + ' VM(s) running') : 'No VM running (can still save default)', runningCount ? 'ok' : 'warn');
  }).catch(function(e) { setStatus('Failed to load VMs: ' + e, 'err'); });
}

function init() {
  map = new maplibregl.Map({
    container: 'map',
    style: STYLE_ROAD,
    center: [105.85, 21.033333],
    zoom: 13
  });
  map.addControl(new maplibregl.NavigationControl({showCompass: false}), 'top-right');
  map.on('click', function(ev) {
    $('results').classList.remove('open');
    setPoint(ev.lngLat.lat, ev.lngLat.lng, false, true);
  });

  $('layerRoad').onclick = function() {
    if (currentStyle !== 'road') { currentStyle = 'road'; map.setStyle(STYLE_ROAD); }
    $('layerRoad').classList.add('active'); $('layerSat').classList.remove('active');
  };
  $('layerSat').onclick = function() {
    if (currentStyle !== 'sat') { currentStyle = 'sat'; map.setStyle(STYLE_SAT); }
    $('layerSat').classList.add('active'); $('layerRoad').classList.remove('active');
  };
  $('favToggle').onclick = function() {
    $('sidebar').classList.toggle('hidden');
    $('favToggle').classList.toggle('active');
    setTimeout(function() { map.resize(); }, 50);
  };
  $('refreshBtn').onclick = function() { loadVms(false); };
  $('searchBtn').onclick = doSearch;
  $('searchBox').addEventListener('keydown', function(e) { if (e.key === 'Enter') doSearch(); });
  document.addEventListener('click', function(e) {
    if (!e.target.closest('.search-wrap')) $('results').classList.remove('open');
  });

  ['latIn', 'lonIn'].forEach(function(id) {
    $(id).addEventListener('paste', function(e) {
      var txt = (e.clipboardData || window.clipboardData).getData('text');
      var pair = parsePair(txt);
      if (pair) { e.preventDefault(); setPoint(pair.lat, pair.lon, true, true); }
    });
    $(id).addEventListener('change', function() {
      var lat = parseFloat($('latIn').value), lon = parseFloat($('lonIn').value);
      if (!isNaN(lat) && !isNaN(lon)) setPoint(lat, lon, true, true);
    });
  });

  $('applyBtn').onclick = function() {
    var lat = parseFloat($('latIn').value), lon = parseFloat($('lonIn').value);
    var vm = $('vmSel').value;
    if (isNaN(lat) || isNaN(lon) || lat < -90 || lat > 90 || lon < -180 || lon > 180) {
      setStatus('Invalid coordinates', 'err'); return;
    }
    if (!vm) { setStatus('No VM selected', 'err'); return; }
    setStatus('Applying...');
    fetch('/api/set', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({vm: vm, lat: lat, lon: lon, save_default: $('saveDef').checked})
    }).then(function(r) { return r.json(); }).then(function(d) {
      if (d.error) { setStatus(d.error, 'err'); return; }
      setStatus(d.message || 'Location applied', d.live ? 'ok' : 'warn');
    }).catch(function(e) { setStatus('Apply failed: ' + e, 'err'); });
  };

  $('saveFavBtn').onclick = function() {
    var lat = parseFloat($('latIn').value), lon = parseFloat($('lonIn').value);
    if (isNaN(lat) || isNaN(lon)) { setStatus('Invalid coordinates', 'err'); return; }
    var defName = (currentAddr ? currentAddr.split(',')[0] : '') || (fmt(lat) + ', ' + fmt(lon));
    var name = window.prompt('Favorite name:', defName);
    if (!name) return;
    fetch('/api/saved', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({action: 'add', name: name.trim(), lat: lat, lon: lon})
    }).then(function(r) { return r.json(); }).then(function(d) {
      if (d.saved) { saved = d.saved; renderFavs(); setStatus('Saved favorite', 'ok'); }
    });
  };

  window.addEventListener('pagehide', function() {
    if (navigator.sendBeacon) navigator.sendBeacon('/api/close', '');
  });

  loadVms(true);
}
</script>
</body>
</html>
"""


def _read_json(path, default):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def _vm_cfg_path(root, index):
    for p in sorted(glob.glob(os.path.join(glob.escape(root), 'vms', '*', 'configs', 'customer_config.json'))):
        vm_dir = os.path.basename(os.path.dirname(os.path.dirname(p)))
        if vm_dir.endswith('-' + str(index)):
            return p
    return None


def _read_vm_default_coords(cfg_path):
    if not cfg_path or not os.path.isfile(cfg_path):
        return None, None
    try:
        t = open(cfg_path, 'r', encoding='utf-8').read()
        mlat = re.search(r'"default_location_latitute"\s*:\s*"(-?\d+(?:\.\d+)?)"', t)
        mlon = re.search(r'"default_location_longtitute"\s*:\s*"(-?\d+(?:\.\d+)?)"', t)
        lat = float(mlat.group(1)) if mlat else None
        lon = float(mlon.group(1)) if mlon else None
        return lat, lon
    except (OSError, ValueError):
        return None, None


def _update_vm_default_coords(cfg_path, lat, lon):
    if not cfg_path or not os.path.isfile(cfg_path):
        return False
    t = open(cfg_path, 'r', encoding='utf-8').read()
    lat_s, lon_s = ('%.13f' % lat).rstrip('0').rstrip('.'), ('%.13f' % lon).rstrip('0').rstrip('.')
    new_t, n1 = re.subn(r'("default_location_latitute"\s*:\s*)"[^"]*"', r'\g<1>"%s"' % lat_s, t)
    new_t, n2 = re.subn(r'("default_location_longtitute"\s*:\s*)"[^"]*"', r'\g<1>"%s"' % lon_s, new_t)
    if n1 and n2:
        tmp = cfg_path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(new_t)
        os.replace(tmp, cfg_path)
        return True
    return False


def _run_manager(root, *args, timeout=20):
    mgr = os.path.join(root, 'nx_main', 'MuMuManager.exe')
    if not os.path.isfile(mgr):
        raise Stop('MuMuManager.exe not found in %s' % os.path.dirname(mgr))
    r = subprocess.run([mgr, *args], cwd=os.path.dirname(mgr), capture_output=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace').strip()


def _list_vms(root):
    rc, out = _run_manager(root, 'info', '-v', 'all')
    if rc != 0:
        return []
    try:
        raw = json.loads(out)
    except ValueError:
        return []
    items = [raw] if isinstance(raw, dict) and 'index' in raw else list(raw.values())
    vms = []
    for v in items:
        if not isinstance(v, dict) or 'index' not in v:
            continue
        idx = str(v['index'])
        lat, lon = _read_vm_default_coords(_vm_cfg_path(root, idx))
        vms.append({
            'index': idx,
            'name': v.get('name') or ('VM ' + idx),
            'running': bool(v.get('is_android_started')),
            'lat': lat,
            'lon': lon,
        })
    vms.sort(key=lambda x: int(x['index']) if x['index'].isdigit() else 9999)
    return vms


def _nominatim(path, params):
    url = 'https://nominatim.openstreetmap.org/' + path + '?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={'User-Agent': 'MuMuVirtualLocation/1.0'})
    with urllib.request.urlopen(req, timeout=8) as resp:
        return json.loads(resp.read().decode('utf-8'))


def _find_browser():
    if os.name == 'nt':
        cands = [
            os.path.join(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)'), r'Microsoft\Edge\Application\msedge.exe'),
            os.path.join(os.environ.get('ProgramFiles', r'C:\Program Files'), r'Microsoft\Edge\Application\msedge.exe'),
            os.path.join(os.environ.get('ProgramFiles', r'C:\Program Files'), r'Google\Chrome\Application\chrome.exe'),
            os.path.join(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)'), r'Google\Chrome\Application\chrome.exe'),
            os.path.join(os.environ.get('LOCALAPPDATA', ''), r'Google\Chrome\Application\chrome.exe'),
        ]
        for p in cands:
            if p and os.path.isfile(p):
                return p
    for cmd in ('msedge', 'google-chrome', 'chromium'):
        p = shutil.which(cmd)
        if p:
            return p
    return None


def make_handler(root, saved_path, init_vm, close_ev):
    page = HTML.replace('__INIT_VM__', json.dumps(str(init_vm or ''))).encode('utf-8')

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send_json(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def _read_body_json(self):
            n = int(self.headers.get('Content-Length') or '0')
            if n <= 0:
                return {}
            return json.loads(self.rfile.read(n).decode('utf-8'))

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(u.query)
            if u.path == '/':
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(page)))
                self.end_headers()
                self.wfile.write(page)
            elif u.path == '/api/vms':
                self._send_json({'root': root, 'vms': _list_vms(root), 'saved': _read_json(saved_path, [])})
            elif u.path == '/api/search':
                q = (qs.get('q') or [''])[0].strip()
                if not q:
                    self._send_json({'results': []})
                    return
                try:
                    data = _nominatim('search', {'format': 'json', 'q': q, 'limit': 8})
                    results = [{'display_name': x.get('display_name', ''), 'lat': float(x['lat']), 'lon': float(x['lon'])} for x in data]
                    self._send_json({'results': results})
                except Exception as e:
                    self._send_json({'error': 'Geocoding failed: %s' % e}, 502)
            elif u.path == '/api/reverse':
                try:
                    lat = float((qs.get('lat') or [''])[0])
                    lon = float((qs.get('lon') or [''])[0])
                    data = _nominatim('reverse', {'format': 'json', 'lat': lat, 'lon': lon})
                    self._send_json({'display_name': data.get('display_name', '')})
                except Exception:
                    self._send_json({'display_name': ''})
            else:
                self.send_error(404)

        def do_POST(self):
            u = urllib.parse.urlparse(self.path)
            if u.path == '/api/close':
                self._send_json({'ok': True})
                close_ev.set()
                return
            try:
                body = self._read_body_json()
            except ValueError:
                self._send_json({'error': 'Invalid JSON'}, 400)
                return
            if u.path == '/api/set':
                vm = str(body.get('vm', '')).strip()
                try:
                    lat = float(body['lat'])
                    lon = float(body['lon'])
                except (KeyError, TypeError, ValueError):
                    self._send_json({'error': 'Invalid lat/lon'}, 400)
                    return
                if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                    self._send_json({'error': 'Coordinates out of range'}, 400)
                    return
                save_def = bool(body.get('save_default'))
                vms = _list_vms(root)
                targets = [v for v in vms if v['running']] if vm == 'all' else [v for v in vms if v['index'] == vm]
                saved_def = False
                if save_def:
                    def_targets = vms if vm == 'all' else targets
                    for v in def_targets:
                        if _update_vm_default_coords(_vm_cfg_path(root, v['index']), lat, lon):
                            saved_def = True
                running_targets = [v for v in targets if v['running']]
                if not running_targets:
                    if saved_def:
                        self._send_json({'ok': True, 'live': False, 'message': 'Saved as VM default (VM is stopped)'})
                    else:
                        self._send_json({'error': 'Target VM is not running (check "Save as VM default" to store it)'}, 409)
                    return
                live_ok, errs = 0, []
                for v in running_targets:
                    rc, out = _run_manager(root, 'control', '-v', v['index'], 'tool', 'location', '-lon', '%.6f' % lon, '-lat', '%.6f' % lat)
                    if rc == 0:
                        live_ok += 1
                    else:
                        errs.append('VM %s: %s' % (v['index'], out or ('exit %d' % rc)))
                if errs and not live_ok:
                    self._send_json({'error': '; '.join(errs)}, 500)
                    return
                msg = 'Set %.6f, %.6f on %d VM(s)' % (lat, lon, live_ok)
                if saved_def:
                    msg += ' + saved default'
                if errs:
                    msg += ' (warnings: %s)' % '; '.join(errs)
                self._send_json({'ok': True, 'live': True, 'message': msg})
            elif u.path == '/api/saved':
                saved = _read_json(saved_path, [])
                act = body.get('action')
                if act == 'add':
                    name = str(body.get('name', '')).strip()[:80]
                    try:
                        lat, lon = float(body['lat']), float(body['lon'])
                    except (KeyError, TypeError, ValueError):
                        self._send_json({'error': 'Invalid coordinates'}, 400)
                        return
                    if not name:
                        self._send_json({'error': 'Name required'}, 400)
                        return
                    saved.append({'name': name, 'lat': lat, 'lon': lon})
                    _write_json(saved_path, saved)
                elif act == 'delete':
                    idx = body.get('index')
                    if isinstance(idx, int) and 0 <= idx < len(saved):
                        saved.pop(idx)
                        _write_json(saved_path, saved)
                self._send_json({'saved': saved})
            else:
                self.send_error(404)

    return Handler


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--root', help='MuMuPlayer folder (default: auto-detected)')
    ap.add_argument('-v', '--vm', default='', help='Pre-select VM index')
    ap.add_argument('--port', type=int, default=0, help='Localhost port (default: random free port)')
    ap.add_argument('--no-browser', action='store_true', help='Run server without launching a browser window')
    a = ap.parse_args()
    root = find_root(a.root)
    saved_path = os.path.join(root, 'configs', 'virtual_location_saved.json')
    close_ev = threading.Event()
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', a.port), make_handler(root, saved_path, a.vm, close_ev))
    port = srv.server_address[1]
    url = 'http://127.0.0.1:%d/' % port
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    print('MuMu Virtual Location running at %s (root: %s)' % (url, root), flush=True)
    if a.no_browser:
        try:
            while not close_ev.wait(0.5):
                pass
        except KeyboardInterrupt:
            pass
    else:
        browser = _find_browser()
        profile_dir = tempfile.mkdtemp(prefix='mumu-vloc-')
        proc = None
        try:
            if browser:
                kw = {}
                if os.name == 'nt':
                    si = subprocess.STARTUPINFO()
                    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                    si.wShowWindow = 1  # SW_SHOWNORMAL (in case launched via SW_HIDE)
                    kw['startupinfo'] = si
                proc = subprocess.Popen([
                    browser,
                    '--app=' + url,
                    '--window-size=980,700',
                    '--user-data-dir=' + profile_dir,
                    '--no-first-run',
                    '--no-default-browser-check',
                    '--disable-extensions',
                ], **kw)
                proc.wait()
            else:
                webbrowser.open(url)
                while not close_ev.wait(0.5):
                    pass
        except KeyboardInterrupt:
            if proc and proc.poll() is None:
                proc.terminate()
        finally:
            shutil.rmtree(profile_dir, ignore_errors=True)
    srv.shutdown()
    srv.server_close()
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Stop as e:
        print('STOPPED: %s' % e, file=sys.stderr)
        sys.exit(1)
