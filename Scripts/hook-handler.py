#!/usr/bin/python3
import json
import os
import re
import sys
import tempfile
import time
import urllib.request

if os.name == "nt":
    import msvcrt
else:
    import fcntl

MONITOR_DIR = os.path.expanduser("~/.gemini/agent-monitor")
STATE_PATH = os.path.join(MONITOR_DIR, "state.json")
LOCK_PATH = os.path.join(MONITOR_DIR, "state.lock")
IDLE_PRUNE_SECONDS = 3600.0
TITLE_MAX_LEN = 64
API_TITLE_RETRY_SECONDS = 8.0
API_TITLE_REFRESH_SECONDS = 120.0
VALID_PROVIDERS = ("antigravity", "codex", "claude", "copilot")


def acquire_lock(lock_file):
    if os.name == "nt":
        try:
            lock_file.seek(0)
            if os.path.getsize(LOCK_PATH) == 0:
                lock_file.write(" ")
                lock_file.flush()
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
        except Exception:
            pass
    else:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)


def release_lock(lock_file):
    if os.name == "nt":
        try:
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        except Exception:
            pass
    else:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def atomic_replace(src, dst):
    last_err = None
    for _ in range(3):
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:
            last_err = exc
            time.sleep(0.03)
    if last_err is not None:
        raise last_err


def is_root_path(path_str):
    s = path_str.strip()
    if s in ("/", "\\", ".", ""):
        return True
    if len(s) >= 2 and s[0].isalpha() and s[1] == ":":
        rest = s[2:].strip("/\\")
        if rest == "":
            return True
    return False


def basename_if_non_root(raw_path):
    if not isinstance(raw_path, str):
        return ""
    cleaned = raw_path.strip().rstrip("/\\")
    if not cleaned or is_root_path(cleaned):
        return ""
    norm = cleaned.replace("\\", "/")
    base = norm.rsplit("/", 1)[-1]
    return base


def parse_tool_args(raw_args):
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str) and raw_args.strip():
        try:
            parsed = json.loads(raw_args)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return {}


def extract_model_name(payload, existing):
    raw = payload.get("modelName")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    m = payload.get("model")
    if isinstance(m, str) and m.strip():
        return m.strip()
    if isinstance(m, dict):
        dn = m.get("display_name") or m.get("id")
        if isinstance(dn, str) and dn.strip():
            return dn.strip()
    return str(existing.get("modelName") or "")


def extract_workspace(payload, existing):
    ws_paths = payload.get("workspacePaths")
    if isinstance(ws_paths, list) and ws_paths:
        base = basename_if_non_root(str(ws_paths[0]))
        if base:
            return base
    ws = payload.get("workspace")
    if isinstance(ws, dict):
        cdir = ws.get("current_dir") or ws.get("project_dir")
        base = basename_if_non_root(cdir)
        if base:
            return base
    cwd = payload.get("cwd")
    base = basename_if_non_root(cwd)
    if base:
        return base
    prev = str(existing.get("workspace") or "")
    if prev in ("Sin workspace", "No workspace"):
        return ""
    return prev


def extract_session_id(payload):
    for key in ("conversationId", "session_id", "thread_id", "sessionId", "threadId"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return "default"


def extract_tool_info(provider, payload):
    if provider == "antigravity":
        tc = payload.get("toolCall")
        if not isinstance(tc, dict):
            tc = {}
        name = str(tc.get("name") or "")
        args = parse_tool_args(tc.get("args"))
        return name, args
    name = str(payload.get("tool_name") or payload.get("toolName") or "")
    args = parse_tool_args(payload.get("tool_input") or payload.get("toolInput") or payload.get("toolArgs"))
    if not name and isinstance(payload.get("toolCall"), dict):
        tc = payload["toolCall"]
        name = str(tc.get("name") or "")
        args = parse_tool_args(tc.get("args"))
    return name, args


_SKIP_TITLE_PREFIXES = (
    "<CONTEXT_SUMMARY>",
    "<SYSTEM_MESSAGE>",
    "[Message]",
    "[Notice]",
    "<local-command-",
    "<command-name>",
)


def clean_conversation_title(raw_text, max_len=TITLE_MAX_LEN):
    if not isinstance(raw_text, str):
        return ""
    text = re.sub(r"</?USER_REQUEST>", "", raw_text, flags=re.IGNORECASE).strip()
    if not text:
        return ""
    for prefix in _SKIP_TITLE_PREFIXES:
        if text.startswith(prefix):
            return ""
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^/[a-zA-Z0-9_-]+\s+(?=\S)", "", text).strip()
    if not text:
        return ""
    if len(text) <= max_len:
        return text
    cut = text[: max_len - 1].rsplit(" ", 1)[0].strip()
    if len(cut) < max(12, max_len // 2):
        cut = text[: max_len - 1].strip()
    return cut + "…"


def fetch_antigravity_conversation_title(conversation_id):
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not addr or not token or conversation_id in ("", "default"):
        return "", ""
    url = "http://{}/product.v1.ConversationService/GetConversation".format(addr)
    body = json.dumps({"conversationId": conversation_id}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": token,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=0.35) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        if not isinstance(data, dict):
            return "", ""
        ann = data.get("annotations")
        if isinstance(ann, dict):
            cleaned = clean_conversation_title(ann.get("title"))
            if cleaned:
                return cleaned, "api"
        st = data.get("state")
        if isinstance(st, dict):
            cleaned = clean_conversation_title(st.get("summary"))
            if cleaned:
                return cleaned, "prompt"
    except Exception:
        pass
    return "", ""


def _extract_text_content(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") in (None, "text", "input_text"):
                txt = item.get("text")
                if isinstance(txt, str) and txt.strip():
                    parts.append(txt)
        return " ".join(parts)
    return ""


def extract_title_from_transcript(transcript_path):
    if not isinstance(transcript_path, str):
        return ""
    path = os.path.expanduser(transcript_path.strip())
    if not path or not os.path.isfile(path):
        return ""
    try:
        total_bytes = 0
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for idx, line in enumerate(f):
                if idx >= 30 or total_bytes >= 32768:
                    break
                total_bytes += len(line)
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if not isinstance(obj, dict):
                    continue
                raw_candidate = ""
                obj_type = obj.get("type")
                if obj_type == "USER_INPUT" and obj.get("source") in ("USER_EXPLICIT", None, ""):
                    raw_candidate = obj.get("content") or ""
                elif obj_type == "user" and not obj.get("isMeta"):
                    msg = obj.get("message")
                    if isinstance(msg, dict):
                        raw_candidate = _extract_text_content(msg.get("content"))
                    else:
                        raw_candidate = _extract_text_content(obj.get("content"))
                elif (
                    obj_type == "event_msg"
                    and isinstance(obj.get("payload"), dict)
                    and obj["payload"].get("type") == "user_message"
                ):
                    raw_candidate = _extract_text_content(obj["payload"].get("message"))
                elif obj.get("role") == "user":
                    raw_candidate = _extract_text_content(obj.get("content"))
                cleaned = clean_conversation_title(raw_candidate)
                if cleaned:
                    return cleaned
    except Exception:
        pass
    return ""


def _unescape_pbtxt_string(raw):
    if not isinstance(raw, str) or "\\" not in raw:
        return raw or ""
    buf = bytearray()
    i = 0
    n = len(raw)
    simple = {"n": 10, "r": 13, "t": 9, '"': 34, "'": 39, "\\": 92}
    while i < n:
        ch = raw[i]
        if ch == "\\" and i + 1 < n:
            nxt = raw[i + 1]
            if nxt in simple:
                buf.append(simple[nxt])
                i += 2
                continue
            if "0" <= nxt <= "7":
                oct_digits = raw[i + 1 : i + 4]
                m = re.match(r"^[0-7]{1,3}", oct_digits)
                if m:
                    buf.append(int(m.group(0), 8) & 0xFF)
                    i += 1 + len(m.group(0))
                    continue
        buf.extend(ch.encode("utf-8", errors="ignore"))
        i += 1
    return buf.decode("utf-8", errors="replace")


def _is_valid_session_segment(val):
    return (
        isinstance(val, str)
        and bool(val)
        and val != "default"
        and "/" not in val
        and "\\" not in val
        and ".." not in val
    )


def _antigravity_app_data_roots(payload=None):
    candidates = []
    if isinstance(payload, dict):
        for pkey in ("artifactDirectoryPath", "transcriptPath", "transcript_path"):
            val = payload.get(pkey)
            if isinstance(val, str) and val.strip():
                norm = os.path.expanduser(val.strip()).replace("\\", "/")
                idx = norm.find("/brain/")
                if idx > 0:
                    root = norm[:idx]
                    if root not in candidates:
                        candidates.append(root)

    env_dir = os.environ.get("ANTIGRAVITY_APP_DATA_DIR", "").strip()
    if env_dir:
        exp = os.path.expanduser(env_dir)
        if exp not in candidates:
            candidates.append(exp)

    for suffix in ("antigravity", "antigravity-cli", "antigravity-ide"):
        root = os.path.expanduser(os.path.join("~/.gemini", suffix))
        if root not in candidates:
            candidates.append(root)
    return candidates


def _read_pbtxt_title_at(pbtxt_path):
    if not os.path.isfile(pbtxt_path):
        return ""
    try:
        with open(pbtxt_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read(4096)
        m = re.search(r'(?:^|\s)title\s*:\s*"((?:[^"\\]|\\.)*)"', content)
        if m:
            return clean_conversation_title(_unescape_pbtxt_string(m.group(1)))
    except Exception:
        pass
    return ""


def read_antigravity_annotation_title(conversation_id, payload=None):
    if not _is_valid_session_segment(conversation_id):
        return ""
    for root in _antigravity_app_data_roots(payload):
        pbtxt = os.path.join(root, "annotations", "{}.pbtxt".format(conversation_id))
        cleaned = _read_pbtxt_title_at(pbtxt)
        if cleaned:
            return cleaned
    return ""


def _find_subagent_descriptor(roots, child_id):
    if not _is_valid_session_segment(child_id):
        return "", ""
    filename = "{}.json".format(child_id)
    for root in roots:
        brain_dir = os.path.join(root, "brain")
        if not os.path.isdir(brain_dir):
            continue
        try:
            with os.scandir(brain_dir) as it:
                for entry in it:
                    if not entry.is_dir():
                        continue
                    sub_path = os.path.join(entry.path, ".system_generated", "subagents", filename)
                    if not os.path.isfile(sub_path):
                        continue
                    try:
                        with open(sub_path, "r", encoding="utf-8", errors="ignore") as sf:
                            data = json.load(sf)
                    except Exception:
                        data = {}
                    role = ""
                    if isinstance(data, dict):
                        desc = data.get("subagentDescriptor")
                        if isinstance(desc, dict):
                            role = clean_conversation_title(
                                desc.get("role") or desc.get("typeName") or "",
                                max_len=40,
                            )
                    return entry.name, role
        except Exception:
            pass
    return "", ""


def resolve_antigravity_parent_context(conversation_id, payload=None, cached_parent_id="", cached_role=""):
    if not _is_valid_session_segment(conversation_id):
        return "", "", ""
    roots = _antigravity_app_data_roots(payload)

    if _is_valid_session_segment(cached_parent_id):
        for root in roots:
            title = _read_pbtxt_title_at(
                os.path.join(root, "annotations", "{}.pbtxt".format(cached_parent_id))
            )
            if title:
                return cached_parent_id, cached_role, title

    parent_id, role = _find_subagent_descriptor(roots, conversation_id)
    if parent_id:
        root_parent = parent_id
        visited = {conversation_id, parent_id}
        for _ in range(4):
            gp_id, _ = _find_subagent_descriptor(roots, root_parent)
            if not gp_id or gp_id in visited:
                break
            visited.add(gp_id)
            root_parent = gp_id

        parent_title = ""
        for root in roots:
            parent_title = _read_pbtxt_title_at(
                os.path.join(root, "annotations", "{}.pbtxt".format(root_parent))
            )
            if parent_title:
                break
        if not parent_title:
            for root in roots:
                tr_path = os.path.join(root, "brain", root_parent, ".system_generated", "logs", "transcript.jsonl")
                parent_title = extract_title_from_transcript(tr_path)
                if parent_title:
                    break
        return root_parent, role, parent_title

    side_pat = re.compile(
        r'side_question_titles\s*:\s*\{\s*key\s*:\s*"'
        + re.escape(conversation_id)
        + r'"\s+value\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}'
    )
    for root in roots:
        ann_dir = os.path.join(root, "annotations")
        if not os.path.isdir(ann_dir):
            continue
        try:
            with os.scandir(ann_dir) as it:
                for entry in it:
                    if not entry.is_file() or not entry.name.endswith(".pbtxt"):
                        continue
                    try:
                        with open(entry.path, "r", encoding="utf-8", errors="ignore") as f:
                            content = f.read(8192)
                    except Exception:
                        continue
                    if conversation_id not in content:
                        continue
                    sm = side_pat.search(content)
                    if not sm:
                        continue
                    p_id = entry.name[:-6]
                    tm = re.search(r'(?:^|\s)title\s*:\s*"((?:[^"\\]|\\.)*)"', content)
                    p_title = clean_conversation_title(_unescape_pbtxt_string(tm.group(1))) if tm else ""
                    s_title = clean_conversation_title(_unescape_pbtxt_string(sm.group(1)), max_len=40)
                    if p_title:
                        return p_id, (s_title if s_title != p_title else ""), p_title
                    if s_title:
                        return p_id, "", s_title
        except Exception:
            pass

    return "", "", ""


def read_copilot_session_title(session_id):
    if (
        not isinstance(session_id, str)
        or not session_id
        or session_id == "default"
        or "/" in session_id
        or "\\" in session_id
        or ".." in session_id
    ):
        return ""
    base = os.environ.get("COPILOT_HOME", "").strip()
    root = os.path.expanduser(base) if base else os.path.expanduser("~/.copilot")
    yaml_path = os.path.join(root, "session-state", session_id, "workspace.yaml")
    if not os.path.isfile(yaml_path):
        return ""
    try:
        with open(yaml_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read(4096)
        found = {}
        for line in content.splitlines():
            for key in ("name", "title", "summary"):
                prefix = "{}:".format(key)
                if line.startswith(prefix):
                    val = line[len(prefix) :].strip().strip('"').strip("'").strip()
                    if val and val.lower() != "new session":
                        cleaned = clean_conversation_title(val)
                        if cleaned and key not in found:
                            found[key] = cleaned
        for key in ("name", "title", "summary"):
            if key in found:
                return found[key]
    except Exception:
        pass
    return ""


def extract_claude_named_title(transcript_path):
    if not isinstance(transcript_path, str):
        return ""
    path = os.path.expanduser(transcript_path.strip())
    if not path or not os.path.isfile(path):
        return ""
    try:
        size = os.path.getsize(path)
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            if size > 65536:
                f.seek(size - 65536)
                _ = f.readline()
            latest = ""
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if not isinstance(obj, dict):
                    continue
                obj_type = obj.get("type")
                cand = ""
                if obj_type == "custom-title":
                    cand = obj.get("customTitle") or ""
                elif obj_type == "agent-name":
                    cand = obj.get("agentName") or ""
                elif obj_type == "summary":
                    cand = obj.get("summary") or ""
                cleaned = clean_conversation_title(cand)
                if cleaned:
                    latest = cleaned
            return latest
    except Exception:
        pass
    return ""


def extract_conversation_title(provider, raw_session_id, payload, existing, now):
    prev_title = str(existing.get("conversationTitle") or "").strip()
    prev_source = str(existing.get("titleSource") or "").strip()
    prev_parent = str(existing.get("parentSessionId") or "").strip()
    prev_role = str(existing.get("subagentRole") or "").strip()
    try:
        prev_checked = float(existing.get("titleCheckedAt") or 0)
    except (TypeError, ValueError):
        prev_checked = 0.0

    for key in (
        "conversationTitle",
        "conversation_title",
        "sessionTitle",
        "session_title",
        "threadName",
        "thread_name",
        "title",
    ):
        cleaned = clean_conversation_title(payload.get(key))
        if cleaned:
            return cleaned, "payload", prev_checked, prev_parent, prev_role

    resolved_parent = prev_parent
    resolved_role = prev_role

    if provider == "antigravity":
        ann_title = read_antigravity_annotation_title(raw_session_id, payload)
        if ann_title:
            return ann_title, "annotation", prev_checked, "", ""
        parent_id, sub_role, parent_title = resolve_antigravity_parent_context(
            raw_session_id,
            payload,
            cached_parent_id=prev_parent,
            cached_role=prev_role,
        )
        if parent_id:
            resolved_parent = parent_id
        if sub_role:
            resolved_role = sub_role
        if parent_title:
            return parent_title, "subagent", prev_checked, resolved_parent, resolved_role
    elif provider == "copilot":
        cp_title = read_copilot_session_title(raw_session_id)
        if cp_title:
            return cp_title, "annotation", prev_checked, "", ""
    elif provider == "claude":
        cc_title = extract_claude_named_title(
            payload.get("transcript_path") or payload.get("transcriptPath")
        )
        if cc_title:
            return cc_title, "annotation", prev_checked, "", ""

    checked_at = prev_checked
    api_candidate = ("", "")
    if (
        provider == "antigravity"
        and os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
        and os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
        and (
            not prev_title
            or (prev_source != "api" and now - prev_checked >= API_TITLE_RETRY_SECONDS)
            or (prev_source == "api" and now - prev_checked >= API_TITLE_REFRESH_SECONDS)
        )
    ):
        api_title, api_src = fetch_antigravity_conversation_title(raw_session_id)
        checked_at = now
        if api_src == "api" and api_title:
            return api_title, "api", checked_at, resolved_parent, resolved_role
        if api_title:
            api_candidate = (api_title, api_src)

    if prev_title:
        return prev_title, (prev_source or "prompt"), checked_at, resolved_parent, resolved_role

    transcript_title = extract_title_from_transcript(
        payload.get("transcriptPath") or payload.get("transcript_path")
    )
    if transcript_title:
        return transcript_title, "transcript", checked_at, resolved_parent, resolved_role

    for key in ("initialPrompt", "prompt", "user_prompt", "lastUserInput"):
        cleaned = clean_conversation_title(payload.get(key))
        if cleaned:
            return cleaned, "prompt", checked_at, resolved_parent, resolved_role

    if api_candidate[0]:
        return api_candidate[0], api_candidate[1], checked_at, resolved_parent, resolved_role

    return "", "", checked_at, resolved_parent, resolved_role


def update_state(provider, payload, event):
    if provider not in VALID_PROVIDERS:
        return

    raw_session_id = extract_session_id(payload)
    composite_id = "{}:{}".format(provider, raw_session_id)
    os.makedirs(MONITOR_DIR, exist_ok=True)
    now = time.time()

    with open(LOCK_PATH, "a+", encoding="utf-8") as lock_file:
        acquire_lock(lock_file)
        try:
            state = {}
            if os.path.exists(STATE_PATH):
                try:
                    with open(STATE_PATH, "r", encoding="utf-8") as sf:
                        loaded = json.load(sf)
                        if isinstance(loaded, dict):
                            state = loaded
                except Exception:
                    state = {}

            sessions = state.get("sessions")
            if not isinstance(sessions, dict):
                sessions = {}

            last_turns = state.get("lastTurnCompletedByProvider")
            if not isinstance(last_turns, dict):
                last_turns = {}

            existing = sessions.get(composite_id)
            if not isinstance(existing, dict):
                existing = {}

            prev_status = existing.get("status", "idle")
            prev_changed_at = existing.get("statusChangedAt", now)
            model_name = extract_model_name(payload, existing)
            workspace = extract_workspace(payload, existing)
            (
                conversation_title,
                title_source,
                title_checked_at,
                parent_session_id,
                subagent_role,
            ) = extract_conversation_title(
                provider, raw_session_id, payload, existing, now
            )

            status = prev_status
            detail = existing.get("detail", "Idle")
            detail_key = existing.get("detailKey", "idle")
            detail_arg = existing.get("detailArg", "")
            waiting_reason = existing.get("waitingReason", "")
            pending_feedback = bool(existing.get("pendingFeedback", False))
            remove_session = False

            if event == "SessionStart":
                status = "active"
                detail = "Starting session..."
                detail_key = "session_start"
                detail_arg = ""
                waiting_reason = ""
                pending_feedback = False
            elif event in ("PreInvocation", "UserPromptSubmit", "PreModelRequest"):
                status = "active"
                detail = "Thinking..."
                detail_key = "thinking"
                detail_arg = ""
                waiting_reason = ""
                pending_feedback = False
            elif event == "PermissionRequest":
                status = "waiting"
                waiting_reason = "permission"
                detail = "Waiting for permission"
                detail_key = "waiting_permission"
                detail_arg = ""
            elif event == "Elicitation":
                status = "waiting"
                waiting_reason = "elicitation"
                detail = "Waiting for confirmation"
                detail_key = "waiting_elicitation"
                detail_arg = ""
            elif event == "ElicitationResult":
                status = "active"
                waiting_reason = ""
                detail = "Processing response..."
                detail_key = "processing_answer"
                detail_arg = ""
            elif event == "Notification":
                notif_type = str(
                    payload.get("notification_type")
                    or payload.get("notificationType")
                    or ""
                )
                if notif_type == "permission_prompt":
                    status = "waiting"
                    waiting_reason = "permission"
                    detail = "Waiting for permission"
                    detail_key = "waiting_permission"
                    detail_arg = ""
                elif notif_type == "elicitation_dialog":
                    status = "waiting"
                    waiting_reason = "elicitation"
                    detail = "Waiting for confirmation"
                    detail_key = "waiting_elicitation"
                    detail_arg = ""
                else:
                    return
            elif event == "PreToolUse":
                name, args = extract_tool_info(provider, payload)
                if name in ("ask_question", "AskUserQuestion", "request_user_input", "ask_user"):
                    status = "waiting"
                    waiting_reason = "question"
                    detail = "Waiting for answer"
                    detail_key = "waiting_question"
                    detail_arg = ""
                elif name == "ask_permission":
                    status = "waiting"
                    waiting_reason = "permission"
                    detail = "Waiting for permission"
                    detail_key = "waiting_permission"
                    detail_arg = ""
                elif name == "notify_user" and args.get("BlockedOnUser") is True:
                    status = "waiting"
                    waiting_reason = "notify"
                    detail = "Waiting for approval"
                    detail_key = "waiting_approval"
                    detail_arg = ""
                elif (
                    provider == "antigravity"
                    and name in ("write_file", "edit_file")
                    and isinstance(args.get("ArtifactMetadata"), dict)
                    and args["ArtifactMetadata"].get("RequestFeedback") is True
                ):
                    pending_feedback = True
                    status = "active"
                    waiting_reason = ""
                    detail = "Preparing plan..."
                    detail_key = "preparing_plan"
                    detail_arg = ""
                else:
                    status = "active"
                    waiting_reason = ""
                    if name:
                        detail = "Running {}".format(name)
                        detail_key = "running_tool"
                        detail_arg = name
                    else:
                        detail = "Running tool"
                        detail_key = "running_tool_generic"
                        detail_arg = ""
            elif event in ("PostToolUse", "PostToolUseFailure"):
                name, _ = extract_tool_info(provider, payload)
                if (
                    name
                    in (
                        "ask_question",
                        "AskUserQuestion",
                        "request_user_input",
                        "ask_user",
                        "ask_permission",
                        "notify_user",
                    )
                    or prev_status == "waiting"
                ):
                    status = "active"
                    waiting_reason = ""
                    detail = "Processing response..."
                    detail_key = "processing_answer"
                    detail_arg = ""
                else:
                    status = "active"
                    waiting_reason = ""
                    detail = "Analyzing result..."
                    detail_key = "analyzing_result"
                    detail_arg = ""
            elif event in ("PostInvocation", "PostModelRequest"):
                pass
            elif event in ("Stop", "StopFailure", "Interrupt"):
                last_turns[provider] = now
                if provider == "antigravity":
                    fully_idle = payload.get("fullyIdle", True)
                    reason = str(payload.get("terminationReason") or "")
                    if fully_idle is False:
                        status = "active"
                        waiting_reason = ""
                        detail = "Background tasks running..."
                        detail_key = "background_tasks"
                        detail_arg = ""
                    elif pending_feedback and reason not in ("USER_CANCELED", "ERROR"):
                        status = "waiting"
                        waiting_reason = "plan_approval"
                        detail = "Waiting for plan approval"
                        detail_key = "waiting_plan_approval"
                        detail_arg = ""
                        pending_feedback = False
                    else:
                        status = "idle"
                        waiting_reason = ""
                        detail = "Idle"
                        detail_key = "idle"
                        detail_arg = ""
                        pending_feedback = False
                else:
                    status = "idle"
                    waiting_reason = ""
                    detail = "Idle"
                    detail_key = "idle"
                    detail_arg = ""
                    pending_feedback = False
            elif event == "SessionEnd":
                remove_session = True

            if remove_session:
                sessions.pop(composite_id, None)
            else:
                status_changed_at = (
                    now if (not existing or status != prev_status) else prev_changed_at
                )
                sessions[composite_id] = {
                    "id": composite_id,
                    "provider": provider,
                    "sessionId": raw_session_id,
                    "status": status,
                    "detail": detail,
                    "detailKey": detail_key,
                    "detailArg": detail_arg,
                    "waitingReason": waiting_reason,
                    "pendingFeedback": pending_feedback,
                    "modelName": model_name,
                    "workspace": workspace,
                    "conversationTitle": conversation_title,
                    "titleSource": title_source,
                    "titleCheckedAt": title_checked_at,
                    "parentSessionId": parent_session_id,
                    "subagentRole": subagent_role,
                    "updatedAt": now,
                    "statusChangedAt": status_changed_at,
                }

            pruned = {}
            for sid, sdata in sessions.items():
                if not isinstance(sdata, dict):
                    continue
                if sdata.get("status") == "idle":
                    updated = sdata.get("updatedAt", 0)
                    if isinstance(updated, (int, float)) and (now - updated) > IDLE_PRUNE_SECONDS:
                        continue
                pruned[sid] = sdata

            state["updatedAt"] = now
            state["lastTurnCompletedByProvider"] = last_turns
            state["sessions"] = pruned

            fd, tmp_path = tempfile.mkstemp(prefix=".state-", suffix=".json", dir=MONITOR_DIR)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as tf:
                    json.dump(state, tf, ensure_ascii=False, indent=2)
                atomic_replace(tmp_path, STATE_PATH)
            except Exception:
                try:
                    if os.path.exists(tmp_path):
                        os.unlink(tmp_path)
                except Exception:
                    pass
        finally:
            release_lock(lock_file)


def emit_contract_response(provider, event):
    if provider == "antigravity":
        if event == "PreToolUse":
            sys.stdout.write(json.dumps({"decision": "allow"}) + "\n")
        elif event == "Stop":
            sys.stdout.write(json.dumps({"decision": "stop"}) + "\n")
        else:
            sys.stdout.write("{}\n")
        sys.stdout.flush()


def main():
    provider = sys.argv[1] if len(sys.argv) > 1 else ""
    fallback_event = sys.argv[2] if len(sys.argv) > 2 else ""
    event = fallback_event
    try:
        raw = sys.stdin.read()
        if raw and raw.strip():
            payload = json.loads(raw)
            if isinstance(payload, dict):
                event = str(
                    payload.get("hookEventName")
                    or payload.get("hook_event_name")
                    or fallback_event
                )
                if provider == "copilot":
                    copilot_event_map = {
                        "sessionStart": "SessionStart",
                        "userPromptSubmitted": "UserPromptSubmit",
                        "preToolUse": "PreToolUse",
                        "postToolUse": "PostToolUse",
                        "postToolUseFailure": "PostToolUseFailure",
                        "permissionRequest": "Notification",
                        "notification": "Notification",
                        "agentStop": "Stop",
                        "subagentStop": "Stop",
                        "sessionEnd": "SessionEnd",
                    }
                    raw_ev = event
                    event = copilot_event_map.get(event, event)
                    if raw_ev == "permissionRequest" and "notification_type" not in payload:
                        payload["notification_type"] = "permission_prompt"
                update_state(provider, payload, event)
    except Exception:
        pass
    finally:
        emit_contract_response(provider, event)


if __name__ == "__main__":
    main()
