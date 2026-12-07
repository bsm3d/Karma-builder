# BSM Karma Builder
# © Benoit Saint-Moulin - 2026
# Version du fichier : 1.7.3
# Fonction du fichier : Helpers to create, mark and set Houdini nodes, including the tag that identifies the tool's own nodes for removal.

# Houdini : 21 and 22

import contextlib
import hou
import re
from .config import TOOL_NODE_TAG_KEY, TOOL_NODE_TAG_VALUE
from .debuglog import _debug, _debug_node_label

# ----------------------------------------
# Settings the build could not apply (parameter missing or value refused, the quiet setters hide it): the build reports them in
# one [WARN] line at the end, so a name that changed in another Houdini version is not lost without a word.
_ignored = []
_last_ignored_report = [""]

def ignored_reset():
    del _ignored[:]

def _note_ignored(node, label):
    entry = "{}.{}".format(node.name(), label)
    if entry not in _ignored:
        _ignored.append(entry)

# bug trouvé et fixé: a setting the build skipped left no trace, except in the debug log. One line, and not again while it stays the same
# (a Live Update builds at every move of a slider)
def ignored_report(log_callback, live=False):
    if not _ignored:
        _last_ignored_report[0] = ""
        return
    text = ", ".join(_ignored[:12]) + (" ... (+{})".format(len(_ignored) - 12) if len(_ignored) > 12 else "")
    _debug("settings not applied: " + ", ".join(_ignored), "WARN")
    if text != _last_ignored_report[0] or not live:
        log_callback("[WARN] {} setting(s) not applied, parameter missing or value refused in this Houdini version: {}".format(len(_ignored), text))
    _last_ignored_report[0] = text

# ------------------------------------------------------------
# bug trouvé et fixé: Houdini marks a node changed even when a parm gets its own value back, so every Live Update
# cooked the whole chain again and restarted Karma. A parm that already holds the value is left alone. Locked,
# animated or odd parms are always written, as before.
def _same_value(p, value):
    try:
        if p.isLocked() or p.keyframes():
            return False
        kind = p.parmTemplate().type()
        if isinstance(value, str):
            if kind == hou.parmTemplateType.String:
                return p.unexpandedString() == value
            if kind == hou.parmTemplateType.Menu:
                return p.evalAsString() == value
            return False
        if isinstance(value, (bool, int, float)) and kind in (hou.parmTemplateType.Int, hou.parmTemplateType.Float,
                                                              hou.parmTemplateType.Toggle, hou.parmTemplateType.Menu):
            return p.eval() == value
    except (hou.Error, TypeError, AttributeError):
        pass
    return False

def _same_tuple(pt, values):
    try:
        values = tuple(values)
        if len(pt) != len(values) or any(p.isLocked() or p.keyframes() for p in pt):
            return False
        return all(isinstance(v, (int, float)) for v in values) and tuple(pt.eval()) == values
    except (hou.Error, TypeError, AttributeError):
        return False

def _pset(node, name, value, log_callback, quiet=False, note=True):
    p = node.parm(name)
    if p is not None:
        if _same_value(p, value):
            return True
        try:
            if p.isLocked(): p.lock(False)
            try:
                p.set(value)
            except TypeError:
                p.set(str(value))
            return True
        except hou.PermissionError:
            _debug("locked parm {}.{}".format(_debug_node_label(node), name))
            if not quiet: log_callback(f"  [WARN] Locked parm: '{name}' on {node.name()}")
            return False
        except hou.OperationFailed as exc:
            # attention -> a value the parm refuses (a menu token that does not exist in this version) must not stop the build
            _debug("parm {}.{} refused {!r}: {}".format(_debug_node_label(node), name, value, exc))
            if not quiet: log_callback(f"  [WARN] '{name}' on {node.name()} refused the value: {exc}")
            elif note: _note_ignored(node, name + " (refused)")
            return False
    _debug("no parm '{}' on {}".format(name, _debug_node_label(node)))
    if note: _note_ignored(node, name)
    return False

# ------------------------------------------------------------------------
def _base_node_type_name(node):
    try:
        return node.type().name().split("::", 1)[0]
    except (hou.Error, AttributeError):
        return ""

def _mark_tool_node(node):
    if node is None:
        return
    try:
        node.setUserData(TOOL_NODE_TAG_KEY, TOOL_NODE_TAG_VALUE)
    except hou.Error:
        pass

# ----------------------------------------------------------------------
# Only the tag proves that the tool built a node. A node that merely has the same name or the same type is the
# user's: it is never deleted, rewired, moved or retagged.
def _is_tool_node_candidate(node, node_name=None):
    if node is None:
        return False
    try:
        return node.userData(TOOL_NODE_TAG_KEY) == TOOL_NODE_TAG_VALUE
    except hou.Error:
        return False

def _get_or_create_node(parent, node_type, node_name):
    n = parent.node(node_name)
    if n is None:
        n = parent.createNode(node_type, node_name)
    elif not _is_tool_node_candidate(n, node_name):
        # a node of the user's that only shares the name: the tool leaves it alone and stops
        raise hou.OperationFailed(
            "{} ({}) was not created by Karma Builder: rename it, the tool never changes nodes it did not build.".format(
                n.path(), _base_node_type_name(n)))
    _mark_tool_node(n)
    return n

# ------------------------------------------------------------
def _safe_connect(node, prev):
    if node is not None and prev is not None and node.input(0) != prev:
        node.setInput(0, prev)

# ------------------------------------------------------------
# Houdini cooks the stage after every node change, and a running Karma viewport restarts each time. While the
# network is being built, cooking is paused (manual update), then put back: one cook at the end. A session that
# was already in manual mode is left alone.
@contextlib.contextmanager
def _paused_cooking(log_callback=None):
    previous = None
    try:
        current = hou.updateModeSetting()
        if current != hou.updateMode.Manual:
            hou.setUpdateMode(hou.updateMode.Manual)
            previous = current
    except (hou.Error, AttributeError) as exc:
        _debug("cooking not paused: {}".format(exc))
    try:
        yield
    finally:
        if previous is not None:
            try:
                hou.setUpdateMode(previous)
            except (hou.Error, AttributeError) as exc:
                _debug("update mode not restored: {}".format(exc))
                if log_callback is not None:
                    log_callback("[WARN] Houdini's update mode could not be put back: set it to Auto Update yourself (status bar).")

# ------------------------------------------------------------
def _get_or_create_stage():
    stage = hou.node("/stage")
    if stage is None:
        obj = hou.node("/obj")
        stage = obj.createNode("lopnet", "karma_render")
    return stage

def _set_light_color(node, rgb):
    color_parm = _find_usd_input_parm(node, "color")
    tuple_candidates = [
        color_parm.tuple().name() if color_parm is not None else "xn__inputscolor_i0a",
        "inputscolor",
        "lightcolor",
        "light_color",
        "color",
    ]
    for parm_name in tuple_candidates:
        pt = node.parmTuple(parm_name)
        if pt is None or len(pt) != 3:
            continue
        if _same_tuple(pt, rgb):
            return True
        try:
            for p in pt:
                if p.isLocked():
                    p.lock(False)
            pt.set(rgb)
            return True
        except (hou.Error, TypeError):
            pass

    for pt in node.parmTuples():
        pname = pt.name().lower()
        if len(pt) == 3 and "color" in pname and ("input" in pname or "light" in pname):
            if _same_tuple(pt, rgb):
                return True
            try:
                for p in pt:
                    if p.isLocked():
                        p.lock(False)
                pt.set(rgb)
                return True
            except (hou.Error, TypeError):
                pass
    return False

# ------------------------------------------------------------
# note=False for the guessed names of an old version that H22 does not have (nothing to report when none exists)
def _set_first_existing_parm(node, parm_names, value, log_callback, note=True):
    for parm_name in parm_names:
        if _pset(node, parm_name, value, log_callback, quiet=True, note=False):
            return True
    if note: _note_ignored(node, "|".join(parm_names))
    return False

# ----------------------------------------------------------------
def _set_first_existing_parm_tuple(node, parm_names, values, log_callback):
    values = tuple(values)
    for parm_name in parm_names:
        pt = node.parmTuple(parm_name)
        if pt is None or len(pt) != len(values):
            continue
        if _same_tuple(pt, values):
            return True
        try:
            for p in pt:
                if p.isLocked():
                    p.lock(False)
            pt.set(values)
            return True
        except (hou.Error, TypeError):
            continue
    _note_ignored(node, "|".join(parm_names))
    return False

# ------------------------------------------------------------
# A merge unplugged then plugged back the same way cooks again: rewire only when the inputs differ.
def _set_inputs(merge, nodes):
    if list(merge.inputs()) == list(nodes):
        return
    for i in range(len(merge.inputs())): merge.setInput(i, None)
    for i, node in enumerate(nodes): merge.setInput(i, node)

# --------------------------------------------------
# ATTENTION -> le suffixe de xn__inputs<token>_<hash> change d'une version à l'autre,
# d'où la recherche par pattern ('width', 'color'...) et jamais par nom exact
def _find_usd_input_parm(node, token):
    pattern = re.compile(r"^xn__inputs{}_(?!control)[a-z0-9]+$".format(re.escape(token)), re.IGNORECASE)
    for parm in node.parms():
        if pattern.match(parm.name()):
            return parm
    return None

# --------------------------------------------------------
def _set_usd_input(node, token, value, log_callback, quiet=True):
    parm = _find_usd_input_parm(node, token)
    if parm is None:
        return False
    return _pset(node, parm.name(), value, log_callback, quiet=quiet)

# ------------------------------------------------------------
def _menu_has_value(parm, value):
    try:
        items = list(parm.menuItems())
    except hou.OperationFailed:
        return True
    return value in items

# ----------------------------------------------------------------------
def _remove_tool_node(stage, node_name, log_callback, reason=""):
    node = stage.node(node_name)
    if node is None or not _is_tool_node_candidate(node, node_name):
        return False
    try:
        node.destroy()
    except hou.OperationFailed as exc:
        log_callback("[WARN] Could not remove {}: {}".format(node_name, exc))
        return False
    if reason:
        log_callback("[INFO] Removed {} ({}).".format(node_name, reason))
    return True

# --------------------------------------------------
def _set_menu_token(node, parm_names, token, log_callback, label=None):
    for name in parm_names:
        parm = node.parm(name)
        if parm is None:
            continue
        if not _menu_has_value(parm, token):
            log_callback("[WARN] {}: '{}' is not available on {}.{}".format(label or name, token, node.name(), name))
            return False
        return _pset(node, name, token, log_callback, quiet=True)
    return False

# ----------------------------------------
def _layout_tool_nodes(stage):
    nodes = [node for node in stage.children() if _is_tool_node_candidate(node, node.name())]
    if nodes:
        stage.layoutChildren(nodes)
