"""Explicit subscription-only Responses transport; no API-key fallback or replay."""
import json
import math
import time
import requests
from urllib3 import exceptions as network_errors
from aurora_chatgpt_auth import (ChatGPTAuth, ChatGPTAuthError, RESOURCE, provider_error, safe_code,
                               validate_registration_id, validate_session_selection, _wait_options)
from aurora_responses_reasoning import completed_response_text
import aurora_execution_evidence as evidence
from aurora_provider_failures import provider_failure


def network_failure_category(error):
    """Describe bounded exception types, never URLs, headers or provider bodies."""
    pending, seen, kinds = [error], set(), set()
    while pending and len(seen) < 16:
        item = pending.pop()
        if not isinstance(item, BaseException) or id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, requests.exceptions.ConnectTimeout) or type(item) is network_errors.ConnectTimeoutError:
            kinds.add("connect_timeout")
        if isinstance(item, (requests.exceptions.ReadTimeout, network_errors.ReadTimeoutError)):
            kinds.add("read_timeout")
        if isinstance(item, (requests.exceptions.SSLError, network_errors.SSLError)):
            kinds.add("tls_error")
        if isinstance(item, (requests.exceptions.ChunkedEncodingError, network_errors.ProtocolError)):
            kinds.add("stream_interrupted")
        pending.extend([item.__cause__, item.__context__])
        pending.extend(arg for arg in item.args[:8] if isinstance(arg, BaseException))
    return next((kind for kind in ("connect_timeout", "read_timeout", "tls_error", "stream_interrupted") if kind in kinds), "network_error")


def subscription_payload(chat):
    """Translate Aurora's text-command protocol, preserving ordered full history."""
    allowed = {"model", "messages", "reasoning_effort", "verbosity", "temperature", "max_tokens", "max_completion_tokens", "service_tier"}
    extra = set(chat) - allowed
    if extra:
        raise ChatGPTAuthError("Unsupported subscription request fields: " + ", ".join(sorted(extra)))
    # Route-inapplicable legacy sampling/length fields are reported explicitly,
    # never forwarded to the subscription endpoint or confused with enforcement.
    omitted = [key for key in ("temperature", "max_tokens", "max_completion_tokens") if key in chat]
    items = []
    for message in chat.get("messages", []):
        role = message.get("role")
        if role not in {"system", "developer", "user", "assistant"}:
            raise ChatGPTAuthError("Unsupported subscription message role.")
        role = "developer" if role == "system" else role
        content = message.get("content")
        if isinstance(content, list):
            parts = []
            for part in content:
                if part.get("type") == "text" and isinstance(part.get("text"), str):
                    parts.append({"type": "output_text" if role == "assistant" else "input_text", "text": part["text"]})
                elif part.get("type") == "image_url" and role == "user":
                    image = part.get("image_url", {})
                    if not isinstance(image.get("url"), str) or not image["url"]:
                        raise ChatGPTAuthError("Invalid subscription image input.")
                    parts.append({"type": "input_image", "image_url": image["url"], "detail": image.get("detail", "auto")})
                else:
                    raise ChatGPTAuthError("Unsupported subscription content part.")
            content = parts
        elif not isinstance(content, str):
            raise ChatGPTAuthError("Invalid subscription message content.")
        items.append({"role": role, "content": content})
    if not items or not chat.get("model"):
        raise ChatGPTAuthError("Subscription request requires a model and history.")
    payload = {"model": chat["model"], "input": items, "store": False, "stream": True}
    if chat.get("reasoning_effort"):
        payload["reasoning"] = {"effort": chat["reasoning_effort"]}
    if chat.get("verbosity"):
        payload["text"] = {"verbosity": chat["verbosity"]}
    if chat.get("service_tier") and chat["service_tier"] != "regular":
        payload["service_tier"] = chat["service_tier"]
    return payload, omitted


def _selection_options(account_id, expected_session):
    if account_id is not None:
        validate_registration_id(account_id)
    validate_session_selection(account_id, expected_session)
    options = {} if account_id is None else {"account_id": account_id}
    if expected_session is not None:
        options["expected_session"] = expected_session
    return options


class _RequestBudget:
    """Cooperative absolute budget; never interrupts protected refresh settlement."""
    def __init__(self, cancellation_token, deadline):
        _wait_options(cancellation_token, deadline)
        self.token, self.deadline = cancellation_token, deadline

    def check(self):
        if self.token is not None:
            self.token.check()
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise ChatGPTAuthError("Subscription request budget expired; no output accepted and no request replayed.")

    def timeout(self, maximum):
        self.check()
        return maximum if self.deadline is None else min(maximum, max(.001, self.deadline - time.monotonic()))


MAX_CATALOGUE_BODY_BYTES = 2 * 1024 * 1024
MAX_CATALOGUE_MODELS = 2048


def validate_catalogue(data):
    """Strict optional catalogue schema; preserve bounded unknown row fields."""
    if not isinstance(data, dict) or not isinstance(data.get("models"), list) or len(data["models"]) > MAX_CATALOGUE_MODELS:
        raise ChatGPTAuthError("Unexpected or oversized subscription catalogue.")
    visible, slugs = [], set()
    for row in data["models"]:
        if not isinstance(row, dict):
            raise ChatGPTAuthError("Invalid subscription catalogue row.")
        if row.get("visibility") != "list":
            continue
        slug = row.get("slug")
        if not isinstance(slug, str) or not slug.strip() or len(slug) > 256 or slug in slugs:
            raise ChatGPTAuthError("Invalid or duplicate subscription catalogue model identity.")
        slugs.add(slug)
        for field, key in (("service_tiers", "id"), ("supported_reasoning_levels", "effort")):
            rows = row.get(field, [])
            if (not isinstance(rows, list) or len(rows) > 128 or any(not isinstance(item, dict)
                    or not isinstance(item.get(key), str) or not item[key] or len(item[key]) > 128 for item in rows)):
                raise ChatGPTAuthError("Invalid subscription catalogue capabilities.")
        if "support_verbosity" in row and type(row["support_verbosity"]) is not bool:
            raise ChatGPTAuthError("Invalid subscription catalogue verbosity capability.")
        visible.append(row)
    # Reject non-JSON numeric constants, including those in retained unknown fields.
    try:
        json.dumps(data, allow_nan=False)
    except (ValueError, TypeError, RecursionError):
        raise ChatGPTAuthError("Invalid subscription catalogue values.") from None
    return visible


def request_subscription_catalogue(bearer, *, idle_seconds=20, total_seconds=20, phase_callback=None):
    """One bounded-body read, called only inside the optional owned process."""
    if not isinstance(bearer, str) or not bearer or len(bearer) > 16384 or '\r' in bearer or '\n' in bearer:
        raise ChatGPTAuthError("Invalid catalogue bearer input.")
    if any(type(v) not in (int, float) or not math.isfinite(v) or not 0 < v <= 600 for v in (idle_seconds, total_seconds)):
        raise ValueError("Invalid catalogue limits.")
    phase = phase_callback or (lambda _value: None)
    deadline = time.monotonic() + total_seconds
    phase("waiting_headers")
    try:
        with requests.get(RESOURCE + "/models", headers={"Authorization": "Bearer " + bearer}, stream=True,
                          allow_redirects=False, timeout=(min(15, total_seconds), idle_seconds)) as response:
            phase("headers_received")
            if response.status_code != 200:
                # Do not read an unbounded error body or disclose provider text.
                raise ChatGPTAuthError("Subscription catalogue HTTP failure; no fallback attempted.")
            length = response.headers.get("Content-Length")
            if length is not None and (not length.isdecimal() or int(length) > MAX_CATALOGUE_BODY_BYTES):
                raise ChatGPTAuthError("Subscription catalogue body exceeds the local limit.")
            body = bytearray()
            for chunk in response.iter_content(chunk_size=8192):
                if time.monotonic() >= deadline:
                    raise ChatGPTAuthError("Subscription catalogue deadline exceeded.")
                if len(body) + len(chunk) > MAX_CATALOGUE_BODY_BYTES:
                    raise ChatGPTAuthError("Subscription catalogue body exceeds the local limit.")
                body.extend(chunk)
            if time.monotonic() >= deadline:
                raise ChatGPTAuthError("Subscription catalogue deadline exceeded.")
        try:
            data = json.loads(body)
        except (ValueError, UnicodeError, RecursionError):
            raise ChatGPTAuthError("Malformed subscription catalogue JSON.") from None
        return validate_catalogue(data)
    except requests.RequestException:
        raise ChatGPTAuthError("Subscription catalogue network failure; no fallback attempted.") from None


def account_models(auth=None, *, account_id=None, expected_session=None, cancellation_token=None, deadline=None,
                   catalogue_policy="legacy", diagnostics=None):
    """Legacy parent HTTP or optional owned catalogue process; refresh stays parent-owned."""
    if catalogue_policy not in ("legacy", "bounded"):
        raise ChatGPTAuthError("Unknown subscription catalogue policy; no request sent.")
    if diagnostics is not None and not isinstance(diagnostics, dict):
        raise ValueError("Catalogue diagnostics must be a dictionary.")
    options = _selection_options(account_id, expected_session)
    waits = _wait_options(cancellation_token, deadline)
    budget = _RequestBudget(cancellation_token, deadline)
    budget.check()
    auth = auth or ChatGPTAuth()
    token, account = auth.access(**options, **waits)
    budget.check()
    if account_id is not None and account != account_id:
        raise ChatGPTAuthError("ChatGPT registration mismatch before model discovery; no request sent.")
    if catalogue_policy == "bounded":
        from aurora_subscription_worker import run_bounded_catalogue, CATALOGUE_TOTAL_SECONDS
        models, worker = run_bounded_catalogue(token, budget, idle_seconds=budget.timeout(CATALOGUE_TOTAL_SECONDS),
            total_seconds=budget.timeout(CATALOGUE_TOTAL_SECONDS))
        if diagnostics is not None:
            diagnostics.update(worker)
        budget.check()
        auth.check_registration(account, **({"expected_session": expected_session} if expected_session is not None else {}), **waits)
        budget.check()
        return account, models
    try:
        with requests.get(RESOURCE + "/models", headers={"Authorization": "Bearer " + token}, timeout=budget.timeout(20)) as response:
            if response.status_code != 200:
                raise provider_error(response)
            data = response.json()
        if not isinstance(data.get("models"), list):
            raise ChatGPTAuthError("Unexpected subscription model catalog; API-key catalogs are not interchangeable.")
        models = [row for row in data["models"] if row.get("visibility") == "list" and isinstance(row.get("slug"), str)]
        budget.check()
        return account, models
    except requests.RequestException:
        raise ChatGPTAuthError("ChatGPT catalog network failure; no fallback attempted.") from None


def consume_events(lines, cancellation_token, *, deadline=None):
    """Discard deltas; only validated completed output can reach command admission."""
    data, event_bytes = [], 0
    done_items = {}
    response_id = None
    partial_output = False
    for line in lines:
        cancellation_token.check()
        if deadline is not None and time.monotonic() >= deadline:
            raise ChatGPTAuthError("Subscription response deadline exceeded; no commands accepted.")
        if isinstance(line, bytes):
            line = line.decode("utf-8")
        if line == "":
            if not data:
                continue
            try:
                event = json.loads("\n".join(data))
            except (ValueError, TypeError):
                raise ChatGPTAuthError("Malformed subscription stream event; no commands accepted.") from None
            data, event_bytes = [], 0
            kind = event.get("type")
            if isinstance(kind, str) and (kind.startswith('response.output_') or kind.startswith('response.function_call_')
                                         or kind.startswith('response.reasoning') or kind.startswith('response.content_part.')):
                partial_output = True
            elif kind not in {'response.created', 'response.in_progress', 'response.queued', 'response.completed',
                              'error', 'response.failed', 'response.incomplete'} and partial_output is not True:
                partial_output = None  # Unknown stream events cannot prove absence of output.
            if kind == "response.created":
                response_id = (event.get("response") or {}).get("id")
            if kind == "response.output_item.done":
                index, item = event.get("output_index"), event.get("item")
                if not isinstance(index, int) or isinstance(index, bool) or index < 0 or index > 1000 or not isinstance(item, dict):
                    raise ChatGPTAuthError("Malformed completed output item.")
                if index in done_items and done_items[index] != item:
                    raise ChatGPTAuthError("Conflicting completed output items.")
                done_items[index] = item
            if kind == "response.completed":
                result = event.get("response", {})
                if response_id and result.get("id") != response_id:
                    raise ChatGPTAuthError("Subscription response identity changed within the stream.")
                if not result.get("output") and done_items:
                    if sorted(done_items) != list(range(len(done_items))):
                        raise ChatGPTAuthError("Incomplete output item sequence.")
                    result = {**result, "output": [done_items[i] for i in sorted(done_items)]}
                answer = completed_response_text(result)
                cancellation_token.check()
                return result, answer
            if kind in {"error", "response.failed", "response.incomplete"}:
                error = event.get("error") or (event.get("response") or {}).get("error") or event
                code = error.get("code", kind) if isinstance(error, dict) else kind
                failed_response = event.get('response')
                if response_id and isinstance(failed_response, dict) and failed_response.get('id') and failed_response['id'] != response_id:
                    raise ChatGPTAuthError('Subscription response identity changed within the failed stream.')
                output = failed_response.get('output') if isinstance(failed_response, dict) else None
                observed = True if partial_output is True or (isinstance(output, list) and bool(output)) else None if partial_output is None or (output is not None and not isinstance(output, list)) else False
                raise ChatGPTAuthError("Subscription response stopped: " + safe_code(code), failure=provider_failure(
                    code=code, transport='chatgpt_subscription', stage='inference', boundary=kind,
                    http_status=200, partial_output_observed=observed))
        elif line.startswith("data:"):
            value = line[5:].lstrip(" ")
            event_bytes += len(value)
            if event_bytes > 8 * 1024 * 1024:
                raise ChatGPTAuthError("Subscription event exceeds local limit; no commands accepted.")
            data.append(value)
    raise ChatGPTAuthError("Subscription stream ended without completion; no commands accepted.")


class CompletedSubscriptionResponse:
    status_code = 200
    def __init__(self, result, answer, *, omitted, account, tier="regular"):
        usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
        self.data = {"id": result.get("id"), "model": result.get("model"),
                     "choices": [{"message": {"role": "assistant", "content": answer}}],
                     "usage": {"prompt_tokens": usage.get("input_tokens"), "completion_tokens": usage.get("output_tokens"), "total_tokens": usage.get("total_tokens")},
                     "aurora_subscription": {"account": account, "omitted_unsupported_fields": omitted,
                         "requested_service_tier": tier, "provider_service_tier": result.get("service_tier", "unknown")}}
    def json(self):
        return self.data


def request_subscription_stream(payload, bearer, cancellation_token, *, idle_seconds=30, total_seconds=180,
                                diagnostics=None, phase_callback=None, chunk_size=None, deadline=None):
    """One HTTP stream; legacy caller stays cooperative, bounded caller owns a process."""
    budget = _RequestBudget(cancellation_token, deadline)
    if deadline is not None:
        budget.check()
        cancellation_token = budget
    diagnostics = diagnostics if diagnostics is not None else {}
    started = last_line = time.monotonic()
    phase = phase_callback or (lambda _value: None)
    evidence.attempt(payload, "chatgpt_subscription_responses", "openai_chatgpt")
    cancellation_token.check()
    phase("waiting_headers")
    try:
        timeout = (15, idle_seconds) if deadline is None else (budget.timeout(15), budget.timeout(idle_seconds))
        with requests.post(RESOURCE + "/responses", headers={"Authorization": "Bearer " + bearer, "Content-Type": "application/json", "Accept": "text/event-stream"},
                           json=payload, stream=True, timeout=timeout) as response:
            diagnostics["headers_seconds"] = round(time.monotonic()-started, 3)
            diagnostics["http_status"] = response.status_code
            diagnostics["provider_request_id"] = evidence.code(response.headers.get("x-request-id"))
            evidence.response(status=response.status_code, headers=response.headers)
            phase("headers_received")
            if response.status_code != 200:
                raise provider_error(response, stage='inference')
            content_type = response.headers.get("Content-Type", "")
            if content_type and "text/event-stream" not in content_type:
                raise ChatGPTAuthError("Subscription provider did not return an event stream.")
            lines = response.iter_lines() if chunk_size is None else response.iter_lines(chunk_size=chunk_size)
            def observed_lines():
                nonlocal last_line
                for line in lines:
                    now = time.monotonic()
                    diagnostics["max_line_gap_seconds"] = round(max(diagnostics.get("max_line_gap_seconds", 0), now-last_line), 3)
                    last_line = now
                    diagnostics["line_count"] = diagnostics.get("line_count", 0)+1
                    if diagnostics["line_count"] == 1:
                        diagnostics["first_line_seconds"] = round(now-started, 3)
                        phase("first_line")
                    yield line
            stream_deadline = time.monotonic()+total_seconds
            if deadline is not None:
                stream_deadline = min(stream_deadline, deadline)
            result, answer = consume_events(observed_lines(), cancellation_token, deadline=stream_deadline)
            evidence.response(body=result)
            if deadline is not None:
                budget.check()
            return result, answer
    except requests.RequestException as error:
        category = network_failure_category(error)
        raise ChatGPTAuthError("Subscription connection interrupted (" + category + "); no commands accepted and no request replayed.",
            failure=provider_failure(code=category, transport='chatgpt_subscription', stage='inference', boundary='network',
                                     http_status=diagnostics.get('http_status'), partial_output_observed=None)) from None
    finally:
        diagnostics["elapsed_seconds"] = round(time.monotonic()-started, 3)


def perform_subscription_request(chat, cancellation_token, auth=None, *, policy="legacy", account_id=None, expected_session=None,
                                 deadline=None, catalogue_policy="legacy"):
    """Optional absolute budget spans preflight/inference/delivery, with safe drain."""
    evidence.instrumented()
    if policy not in {"legacy", "bounded"}:
        raise ChatGPTAuthError("Unknown subscription request policy; no request sent.")
    if catalogue_policy not in ("legacy", "bounded"):
        raise ChatGPTAuthError("Unknown subscription catalogue policy; no request sent.")
    options = _selection_options(account_id, expected_session)
    # Omission preserves legacy injected-auth/transport call shapes and defaults.
    budget = _RequestBudget(cancellation_token, deadline) if deadline is not None else None
    waits = _wait_options(cancellation_token, deadline) if budget is not None else {}
    if budget is not None:
        budget.check()
        cancellation_token = budget
    auth = auth or ChatGPTAuth()
    payload, omitted = subscription_payload(chat)
    cancellation_token.check()
    catalogue_diagnostics = {}
    catalogue_options = {} if catalogue_policy == "legacy" else dict(catalogue_policy=catalogue_policy,
        diagnostics=catalogue_diagnostics, cancellation_token=cancellation_token)
    account, models = account_models(auth, **options, **{**waits, **catalogue_options})
    if budget is not None:
        budget.check()
    if account_id is not None and account != account_id:
        raise ChatGPTAuthError("ChatGPT model catalog registration mismatch; no inference sent.")
    if payload["model"] not in {row["slug"] for row in models}:
        raise ChatGPTAuthError("Requested model is not listed for this ChatGPT account; choose an available model in Connection settings.")
    profile = next(row for row in models if row["slug"] == payload["model"])
    tiers = {row.get("id") for row in profile.get("service_tiers", [])}
    if payload.get("service_tier") and payload["service_tier"] not in tiers:
        raise ChatGPTAuthError("Requested speed tier is not advertised for this account/model; select Regular or another advertised tier.")
    levels = {row.get("effort") for row in profile.get("supported_reasoning_levels", [])}
    if payload.get("reasoning") and payload["reasoning"]["effort"] not in levels:
        raise ChatGPTAuthError("Requested reasoning effort is not advertised for this account/model.")
    if payload.get("text") and not profile.get("support_verbosity"):
        raise ChatGPTAuthError("Requested verbosity is unsupported for this account/model.")
    token, current = auth.access(**options, **waits)
    if current != account:
        raise ChatGPTAuthError("ChatGPT account changed before inference; retry explicitly.")
    cancellation_token.check()
    if policy == "bounded":
        from aurora_subscription_worker import run_bounded_stream, BOUNDED_IDLE_SECONDS, BOUNDED_TOTAL_SECONDS
        limits = {} if budget is None else dict(idle_seconds=budget.timeout(BOUNDED_IDLE_SECONDS),
                                               total_seconds=budget.timeout(BOUNDED_TOTAL_SECONDS))
        result, answer, diagnostics = run_bounded_stream(payload, token, cancellation_token, **limits)
    else:
        diagnostics = {}
        result, answer = request_subscription_stream(payload, token, cancellation_token, diagnostics=diagnostics,
                                                     **({"deadline": deadline} if budget is not None else {}))
    cancellation_token.check()
    if account_id is not None:
        auth.check_registration(account_id, **({"expected_session": expected_session} if expected_session is not None else {}), **waits)
        cancellation_token.check()
    response = CompletedSubscriptionResponse(result, answer, omitted=omitted, account=account, tier=payload.get("service_tier", "regular"))
    response.data["aurora_subscription"].update(request_policy=policy, transport_diagnostics=diagnostics)
    if catalogue_policy != "legacy":
        response.data["aurora_subscription"].update(catalogue_policy=catalogue_policy, catalogue_diagnostics=catalogue_diagnostics)
    if expected_session is not None:
        response.data["aurora_subscription"]["session_generation"] = expected_session
    if budget is not None:
        response.data["aurora_subscription"]["request_budget"] = dict(policy="cooperative_absolute", hard_termination=False)
        budget.check()
    return response
