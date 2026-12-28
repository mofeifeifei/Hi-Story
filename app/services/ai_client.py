from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from math import ceil
from typing import Any
from urllib.parse import urlparse

from app.services.mock_responses import build_mock_response
from app.utils.config import load_config


class AIClientError(RuntimeError):
    def __init__(self, message: str, *, raw: str = "") -> None:
        super().__init__(message)
        self.raw = raw


logger = logging.getLogger(__name__)


def estimate_tokens(text: str) -> int:
    content = str(text or "")
    compact = re.sub(r"\s+", "", content)
    if not compact:
        return 0
    cjk_chars = len(re.findall(r"[\u4e00-\u9fff]", compact))
    other_chars = max(0, len(compact) - cjk_chars)
    return max(1, ceil(cjk_chars / 1.6 + other_chars / 4))


class AIClient:
    """In-process streaming-first HTTP client with instant socket cancellation and connection pooling."""

    def __init__(self, config: dict[str, Any] | None = None):
        self.config = config or load_config()
        self._session: Any | None = None
        self._active_response: Any | None = None
        self._io_lock = threading.Lock()
        self._last_usage_by_agent: dict[str, dict[str, Any]] = {}
        self._last_call_by_agent: dict[str, dict[str, Any]] = {}
        self._last_response_meta_by_agent: dict[str, dict[str, Any]] = {}
        self._closed = False
        self._response_format_override: bool | None = None

    def model_for(self, agent_name: str) -> str:
        agent_models = self.config.get("agent_models", {})
        if agent_name == "reviewer" and not agent_models.get(agent_name) and self.config.get("review_model"):
            return str(self.config["review_model"])
        return agent_models.get(agent_name) or self.config.get("default_model", "")

    def complete(
        self,
        agent_name: str,
        system_prompt: str,
        user_prompt: str,
        *,
        json_mode: bool = False,
        mock_hint: dict[str, Any] | None = None,
        output_attempts: int = 1,
        allow_truncated_output: bool = False,
    ) -> str:
        if self._closed:
            raise AIClientError("AI 请求已取消。")
        api_key = self.config.get("api_key") or os.getenv("NOVEL_AI_API_KEY") or os.getenv("OPENAI_API_KEY")
        input_chars = len(system_prompt) + len(user_prompt)
        input_tokens = estimate_tokens(system_prompt) + estimate_tokens(user_prompt)
        started = time.perf_counter()
        self._last_usage_by_agent.pop(agent_name, None)
        self._last_call_by_agent.pop(agent_name, None)
        self._last_response_meta_by_agent.pop(agent_name, None)

        if self.config.get("mock_mode", True):
            output = build_mock_response(agent_name, user_prompt, json_mode=json_mode, hint=mock_hint or {})
            self._last_response_meta_by_agent[agent_name] = {"finish_reason": "stop"}
            self._record_usage(agent_name, input_chars, output, input_tokens, started)
            if not str(output or "").strip():
                self._record_failed_call(agent_name, input_chars, input_tokens, started, "模型返回空内容")
                raise AIClientError(f"{agent_name} 模型返回空内容，请重试。")
            self._record_successful_call(agent_name)
            return output

        if self.config.get("requires_openai_auth", True) and not api_key:
            self._record_failed_call(agent_name, input_chars, input_tokens, started, "缺少 API Key")
            raise AIClientError("缺少 API Key。请在工作台的“设置”页填写，或重新开启 mock 模式。")

        wire_api = str(self.config.get("wire_api", "chat_completions")).lower()
        logger.info(
            "AI request start agent=%s model=%s wire=%s json=%s input_chars=%s",
            agent_name,
            self.model_for(agent_name),
            wire_api,
            json_mode,
            input_chars,
        )
        try:
            output = ""
            output_attempts = max(1, min(2, int(output_attempts or 1)))
            truncated = False
            attempt_metas: list[dict[str, Any]] = []
            base_output_budget = self._effective_max_output_tokens(agent_name)
            for output_attempt in range(output_attempts):
                self._last_response_meta_by_agent.pop(agent_name, None)
                output_budget = base_output_budget
                if output_attempt > 0 and truncated and base_output_budget > 0:
                    output_budget = max(
                        base_output_budget,
                        min(64_000, max(base_output_budget + 8_000, ceil(base_output_budget * 1.5))),
                    )
                if self._protocol() == "anthropic":
                    output = self._call_anthropic(
                        agent_name=agent_name,
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        api_key=api_key,
                        json_mode=json_mode,
                        max_output_tokens=output_budget,
                    )
                elif wire_api == "responses":
                    output = self._call_responses_api(
                        agent_name=agent_name,
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        api_key=api_key,
                        json_mode=json_mode,
                        max_output_tokens=output_budget,
                    )
                else:
                    output = self._call_chat_completions(
                        agent_name=agent_name,
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        api_key=api_key,
                        json_mode=json_mode,
                        max_output_tokens=output_budget,
                    )
                attempt_meta = dict(self._last_response_meta_by_agent.get(agent_name, {}))
                attempt_meta["max_output_tokens"] = output_budget
                attempt_metas.append(attempt_meta)
                finish_reason = str(attempt_meta.get("finish_reason") or "").lower()
                truncated = finish_reason in {"length", "max_tokens", "max_output_tokens"}
                if str(output or "").strip() and not truncated:
                    break
                if str(output or "").strip() and truncated and allow_truncated_output:
                    break
                if output_attempt + 1 < output_attempts:
                    logger.warning("AI returned %s output agent=%s; retrying once", "truncated" if truncated else "empty", agent_name)

            if attempt_metas:
                final_meta = attempt_metas[-1]
                self._last_response_meta_by_agent[agent_name] = {
                    **final_meta,
                    "input_tokens": sum(int(item.get("input_tokens") or 0) for item in attempt_metas),
                    "output_tokens": sum(int(item.get("output_tokens") or 0) for item in attempt_metas),
                    "attempts": len(attempt_metas),
                }
            self._record_usage(agent_name, input_chars, output, input_tokens, started)
            agent_label = {
                "planner": "策划",
                "writer": "写作",
                "reviewer": "审稿",
                "reviser": "修订",
                "memory": "记忆",
            }.get(agent_name, agent_name)
            if truncated:
                if allow_truncated_output and str(output or "").strip():
                    self._record_successful_call(agent_name)
                    return output
                retry_note = "程序已自动重试一次；" if output_attempts > 1 else ""
                effective_budget = int(
                    self._last_response_meta_by_agent.get(agent_name, {}).get("max_output_tokens")
                    or base_output_budget
                    or 0
                )
                budget_note = f"本次有效上限为 {effective_budget} Token。" if effective_budget else ""
                reasoning_note = (
                    "请提高最大输出令牌，或降低模型推理强度。"
                    if self._supports_reasoning()
                    else "当前接口不支持由程序调节推理强度，请提高输出上限或改用支持更大输出的模型。"
                )
                raise AIClientError(
                    f"{agent_label}模型输出达到 Token 上限，有效内容未完整返回。"
                    f"{retry_note}{budget_note}{reasoning_note}",
                    raw=str(output or "")[-8000:],
                )
            if not str(output or "").strip():
                attempt_label = "连续两次" if output_attempts > 1 else ""
                raise AIClientError(f"{agent_label}模型{attempt_label}返回空内容，请稍后重试或更换模型。")
            self._record_successful_call(agent_name)
            return output
        except Exception as exc:
            self._record_failed_call(agent_name, input_chars, input_tokens, started, str(exc))
            raise
        finally:
            logger.info("AI request end agent=%s elapsed=%.1fs", agent_name, time.perf_counter() - started)

    def last_usage(self, agent_name: str) -> dict[str, Any]:
        return dict(self._last_usage_by_agent.get(agent_name, {}))

    def last_call(self, agent_name: str) -> dict[str, Any]:
        return dict(self._last_call_by_agent.get(agent_name, {}))

    def close(self) -> None:
        self._closed = True
        with self._io_lock:
            resp = self._active_response
            self._active_response = None
            session = self._session
            self._session = None
        if resp is not None:
            try:
                raw = getattr(resp, "raw", None)
                if raw is not None and hasattr(raw, "close"):
                    raw.close()
                resp.close()
            except Exception:  # noqa: BLE001
                pass
        if session is not None:
            try:
                session.close()
            except Exception:  # noqa: BLE001
                pass

    def _get_session(self, requests_module: Any) -> Any:
        with self._io_lock:
            if self._closed:
                raise AIClientError("AI 请求已取消。")
            if self._session is None:
                session = requests_module.Session()
                session.trust_env = bool(self.config.get("use_system_proxy", False))
                self._session = session
            return self._session

    def _record_usage(
        self,
        agent_name: str,
        input_chars: int,
        output: str,
        input_tokens: int,
        started: float,
    ) -> None:
        output_chars = len(output or "")
        response_meta = self._last_response_meta_by_agent.get(agent_name, {})
        server_input_tokens = int(response_meta.get("input_tokens") or 0)
        server_output_tokens = int(response_meta.get("output_tokens") or 0)
        output_tokens = server_output_tokens or estimate_tokens(output or "")
        self._last_usage_by_agent[agent_name] = {
            "input_chars": input_chars,
            "output_chars": output_chars,
            "estimated_input_tokens": server_input_tokens or input_tokens,
            "estimated_output_tokens": output_tokens,
            "estimated_total_tokens": (server_input_tokens or input_tokens) + output_tokens,
            "elapsed_seconds": round(time.perf_counter() - started, 1),
            "finish_reason": str(response_meta.get("finish_reason") or ""),
        }

    def _record_successful_call(self, agent_name: str) -> None:
        self._last_call_by_agent[agent_name] = {
            **self.last_usage(agent_name),
            "status": "ok",
            "error": "",
        }

    def _record_failed_call(
        self,
        agent_name: str,
        input_chars: int,
        input_tokens: int,
        started: float,
        error: str,
    ) -> None:
        elapsed = round(time.perf_counter() - started, 1)
        usage = self.last_usage(agent_name)
        response_meta = self._last_response_meta_by_agent.get(agent_name, {})
        self._last_call_by_agent[agent_name] = {
            "input_chars": input_chars,
            "output_chars": int(usage.get("output_chars") or 0),
            "estimated_input_tokens": int(usage.get("estimated_input_tokens") or input_tokens),
            "estimated_output_tokens": int(usage.get("estimated_output_tokens") or 0),
            "estimated_total_tokens": int(usage.get("estimated_total_tokens") or input_tokens),
            "elapsed_seconds": elapsed,
            "finish_reason": str(response_meta.get("finish_reason") or usage.get("finish_reason") or "error"),
            "status": "failed",
            "error": str(error or "模型调用失败")[:1000],
        }

    def test_connection(self) -> dict[str, Any]:
        if self.config.get("mock_mode", True):
            return {
                "ok": True,
                "message": "当前为 mock 模式，程序流程可用，但没有调用外部 API。",
                "wire_api": self.config.get("wire_api", ""),
                "model": self.model_for("planner"),
            }
        text = self.complete(
            "planner",
            "你是 API 连通性测试助手。只需要回答短句。",
            "请只回复：连接成功",
        )
        return {
            "ok": True,
            "message": text[:200] or "连接成功",
            "wire_api": self.config.get("wire_api", ""),
            "model": self.model_for("planner"),
        }

    def list_models(self) -> list[dict[str, str]]:
        """Return models exposed by an OpenAI-compatible /models endpoint."""
        requests = self._import_requests()
        base_url = str(self.config.get("base_url", "") or "").strip().rstrip("/")
        parsed_url = urlparse(base_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise AIClientError("接口地址无效，请填写完整的 http:// 或 https:// 地址。")
        api_key = self._resolve_api_key()
        if self.config.get("requires_openai_auth", True) and not api_key:
            raise AIClientError("尚未配置 API 密钥，请先填写密钥再获取模型。")

        url = f"{base_url}/models"
        timeout = min(60, int(self.config.get("timeout", 300) or 300))
        response = self._request_once(
            requests_module=requests,
            method="GET",
            url=url,
            headers=self._headers(api_key),
            payload=None,
            connect_timeout=min(20, timeout),
            read_timeout=timeout,
            api_name="模型列表接口",
        )
        if response.status_code == 401:
            raise AIClientError("API 密钥无效，模型列表接口拒绝了认证。")
        if response.status_code == 403:
            raise AIClientError("当前 API 密钥无权读取模型列表。")
        if response.status_code == 404:
            raise AIClientError("该接口地址未提供 /models 模型列表，请核对接口地址，或继续手动填写模型名称。")
        self._raise_for_status(response, "模型列表接口")

        data = self._response_json(response, "模型列表接口")
        raw_models = data.get("data")
        if raw_models is None:
            raw_models = data.get("models")
        if not isinstance(raw_models, list):
            raise AIClientError("模型列表接口返回格式无法识别，请继续手动填写模型名称。")

        by_id: dict[str, dict[str, str]] = {}
        for item in raw_models[:5000]:
            if isinstance(item, str):
                model_id, owner = item.strip(), ""
            elif isinstance(item, dict):
                model_id = str(item.get("id") or item.get("name") or "").strip()
                owner = str(item.get("owned_by") or item.get("owner") or "").strip()
            else:
                continue
            if not model_id or len(model_id) > 300:
                continue
            by_id.setdefault(model_id, {"id": model_id, "owned_by": owner[:120]})
        return sorted(by_id.values(), key=lambda item: item["id"].casefold())

    def get_balance(self) -> dict[str, Any]:
        requests = self._import_requests()
        base_url = str(self.config.get("base_url", "") or "").strip().rstrip("/")
        parsed_base = urlparse(base_url)
        if parsed_base.scheme not in {"http", "https"} or not parsed_base.netloc:
            raise AIClientError("接口地址无效，请填写完整的 http:// 或 https:// 地址。")
        api_key = self._resolve_api_key()
        if self.config.get("requires_openai_auth", True) and not api_key:
            raise AIClientError("尚未配置 API 密钥，无法查询余额。")

        urls: list[str] = []
        custom_url = str(self.config.get("balance_url", "") or "").strip()
        if custom_url:
            parsed_custom = urlparse(custom_url)
            if parsed_custom.scheme not in {"http", "https"} or parsed_custom.netloc != parsed_base.netloc:
                raise AIClientError("余额查询地址必须是完整的 http:// 或 https:// 地址，并且与模型接口使用同一域名。")
            urls.append(custom_url.rstrip("/"))
        root_url = base_url[:-3] if base_url.lower().endswith("/v1") else base_url
        urls.extend([f"{base_url}/user/balance", f"{root_url}/user/balance", f"{base_url}/dashboard/billing/credit_grants"])
        urls = list(dict.fromkeys(urls))
        timeout = min(30, max(5, int(self.config.get("timeout", 300) or 300)))
        for url in urls:
            try:
                response = self._request_once(
                    requests_module=requests,
                    method="GET",
                    url=url,
                    headers=self._headers(api_key),
                    payload=None,
                    connect_timeout=min(15, timeout),
                    read_timeout=timeout,
                    api_name="余额查询接口",
                )
            except AIClientError:
                if custom_url and url == custom_url.rstrip("/"):
                    raise
                continue
            if response.status_code == 404:
                continue
            if response.status_code == 401:
                raise AIClientError("API 密钥无效，余额查询接口拒绝了认证。")
            if response.status_code == 403:
                raise AIClientError("当前 API 密钥无权查询账户余额。")
            if self._looks_like_html(response):
                if custom_url and url == custom_url.rstrip("/"):
                    raise AIClientError("自定义余额地址返回了网页 HTML，不是余额 JSON 接口。")
                continue
            self._raise_for_status(response, "余额查询接口")
            try:
                data = self._response_json(response, "余额查询接口")
            except AIClientError:
                if custom_url and url == custom_url.rstrip("/"):
                    raise
                continue
            normalized = self._normalize_balance(data, url)
            if normalized is not None:
                return normalized
            if custom_url and url == custom_url.rstrip("/"):
                raise AIClientError("自定义余额接口返回成功，但程序没有找到余额字段。")
        return {
            "supported": False,
            "balances": [],
            "message": "当前中转站没有发现可由模型 API Key 读取的余额接口。请在高级设置填写余额 JSON API；如果中转站只提供后台网页，请登录后台查看余额。",
        }

    def _call_chat_completions(
        self,
        *,
        agent_name: str,
        system_prompt: str,
        user_prompt: str,
        api_key: str,
        json_mode: bool,
        max_output_tokens: int = 0,
    ) -> str:
        requests = self._import_requests()
        base_url = str(self.config.get("base_url", "")).rstrip("/")
        if not base_url:
            raise AIClientError("config.json 缺少 base_url")

        payload: dict[str, Any] = {
            "model": self.model_for(agent_name),
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": True,
        }
        reasoning_effort = str(self.config.get("model_reasoning_effort", "") or "").strip()
        if reasoning_effort and self._supports_reasoning():
            payload["reasoning_effort"] = reasoning_effort
        else:
            payload["temperature"] = self._temperature()
        if max_output_tokens > 0:
            payload["max_tokens"] = max_output_tokens
        if json_mode and self._supports_response_format():
            payload["response_format"] = {"type": "json_object"}

        try:
            text, meta = self._post_streaming(
                requests_module=requests,
                agent_name=agent_name,
                url=f"{base_url}/chat/completions",
                headers=self._headers(api_key),
                payload=payload,
                api_name="AI Chat Completions API",
                protocol="chat_completions",
            )
        except AIClientError as exc:
            if json_mode and self._supports_response_format() and self._is_response_format_error(exc):
                self._response_format_override = False
                logger.warning("response_format is unsupported; retrying without JSON response format")
                return self._call_chat_completions(
                    agent_name=agent_name,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    api_key=api_key,
                    json_mode=False,
                    max_output_tokens=max_output_tokens,
                )
            raise
        self._last_response_meta_by_agent[agent_name] = meta
        return text

    def _call_anthropic(
        self,
        *,
        agent_name: str,
        system_prompt: str,
        user_prompt: str,
        api_key: str,
        json_mode: bool,
        max_output_tokens: int = 0,
    ) -> str:
        requests = self._import_requests()
        base_url = str(self.config.get("base_url", "") or "").strip().rstrip("/")
        if not base_url:
            raise AIClientError("config.json 缺少 base_url")
        if base_url.endswith("/messages"):
            url = base_url
        elif base_url.endswith("/v1"):
            url = f"{base_url}/messages"
        else:
            url = f"{base_url}/v1/messages"
        output_limit = max_output_tokens or int(self.config.get("max_output_tokens", 12000) or 12000)
        payload: dict[str, Any] = {
            "model": self.model_for(agent_name),
            "system": f"{system_prompt}\n\n只输出合法 JSON，不要使用 Markdown 代码块。" if json_mode else system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
            "max_tokens": output_limit,
            "temperature": self._temperature(),
            "stream": True,
        }
        text, meta = self._post_streaming(
            requests_module=requests,
            agent_name=agent_name,
            url=url,
            headers=self._headers(api_key),
            payload=payload,
            api_name="Anthropic Messages API",
            protocol="anthropic",
        )
        self._last_response_meta_by_agent[agent_name] = meta
        return text.strip()

    def _call_responses_api(
        self,
        *,
        agent_name: str,
        system_prompt: str,
        user_prompt: str,
        api_key: str,
        json_mode: bool,
        max_output_tokens: int = 0,
    ) -> str:
        requests = self._import_requests()
        base_url = str(self.config.get("base_url", "")).rstrip("/")
        if not base_url:
            raise AIClientError("config.json 缺少 base_url")

        payload: dict[str, Any] = {
            "model": self.model_for(agent_name),
            "instructions": system_prompt,
            "input": user_prompt,
            "stream": True,
        }
        reasoning_effort = str(self.config.get("model_reasoning_effort", "") or "").strip()
        if reasoning_effort and self._supports_reasoning():
            payload["reasoning"] = {"effort": reasoning_effort}
        else:
            payload["temperature"] = self._temperature()
        if self.config.get("disable_response_storage", True) and self._supports_response_storage_flag():
            payload["store"] = False
        if json_mode and self._supports_response_format():
            payload["text"] = {"format": {"type": "json_object"}}
        if max_output_tokens > 0:
            payload["max_output_tokens"] = max_output_tokens

        try:
            text, meta = self._post_streaming(
                requests_module=requests,
                agent_name=agent_name,
                url=f"{base_url}/responses",
                headers=self._headers(api_key),
                payload=payload,
                api_name="AI Responses API",
                protocol="responses",
            )
        except AIClientError as exc:
            if json_mode and self._supports_response_format() and self._is_response_format_error(exc):
                self._response_format_override = False
                logger.warning("response_format is unsupported; retrying without JSON response format")
                return self._call_responses_api(
                    agent_name=agent_name,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    api_key=api_key,
                    json_mode=False,
                    max_output_tokens=max_output_tokens,
                )
            raise
        self._last_response_meta_by_agent[agent_name] = meta
        return text

    def _post_streaming(
        self,
        *,
        requests_module: Any,
        agent_name: str,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        api_name: str,
        protocol: str,
    ) -> tuple[str, dict[str, Any]]:
        read_timeout = self._read_timeout(agent_name)
        connect_timeout = min(30, read_timeout)
        max_retries = min(5, max(0, int(self.config.get("max_retries", 2) or 0)))
        last_error: Exception | None = None
        for attempt in range(max_retries + 1):
            if self._closed:
                raise AIClientError("AI 请求已取消。")
            session = self._get_session(requests_module)
            started_attempt = time.monotonic()
            resp = None
            try:
                resp = session.post(
                    url,
                    headers=headers,
                    json=payload,
                    timeout=(connect_timeout, read_timeout),
                    proxies=self._request_proxies(),
                    stream=True,
                )
                with self._io_lock:
                    if self._closed:
                        resp.close()
                        raise AIClientError("AI 请求已取消。")
                    self._active_response = resp

                if resp.status_code in {408, 409, 425, 429} or resp.status_code >= 500:
                    if attempt < max_retries:
                        delay = self._retry_delay(attempt, resp)
                        resp.close()
                        logger.warning("%s HTTP %s, retry %s/%s after %.1fs", api_name, resp.status_code, attempt + 1, max_retries, delay)
                        self._interruptible_sleep(delay)
                        continue
                self._raise_for_status(resp, api_name)
                return self._consume_response(resp, protocol=protocol, api_name=api_name)
            except AIClientError:
                raise
            except requests_module.exceptions.RequestException as exc:
                if self._closed:
                    raise AIClientError("AI 请求已取消。") from exc
                last_error = exc
                elapsed = time.monotonic() - started_attempt
                # Retry fast connect/handshake timeouts (< connect_timeout + 5s); don't retry full read timeout.
                is_full_read_timeout = isinstance(exc, requests_module.exceptions.ReadTimeout) and elapsed >= max(connect_timeout + 5, read_timeout * 0.5)
                if is_full_read_timeout or attempt >= max_retries:
                    break
                delay = self._retry_delay(attempt, None)
                logger.warning("%s request error (%.1fs), retry %s/%s after %.1fs: %s", api_name, elapsed, attempt + 1, max_retries, delay, exc)
                self._interruptible_sleep(delay)
            finally:
                with self._io_lock:
                    if self._active_response is resp:
                        self._active_response = None
                if resp is not None:
                    try:
                        resp.close()
                    except Exception:  # noqa: BLE001
                        pass
        raise AIClientError(
            self._friendly_request_error(last_error, api_name, url, read_timeout, agent_name=agent_name)
        )

    def _consume_response(self, resp: Any, *, protocol: str, api_name: str) -> tuple[str, dict[str, Any]]:
        content_type = str(resp.headers.get("Content-Type") or "").lower()
        if "text/event-stream" in content_type:
            return self._consume_sse(resp, protocol=protocol)
        # Some OpenAI-compatible relays ignore stream=True and return plain JSON directly.
        body_chunks: list[bytes] = []
        for chunk in resp.iter_content(chunk_size=16384):
            if self._closed:
                raise AIClientError("AI 请求已取消。")
            if chunk:
                body_chunks.append(chunk)
        raw_text = b"".join(body_chunks).decode(resp.encoding or "utf-8", errors="replace").strip()
        if raw_text.startswith("data:") or "\ndata:" in raw_text:
            return self._parse_sse_lines(raw_text.splitlines(), protocol=protocol)
        try:
            data = json.loads(raw_text)
        except ValueError as exc:
            raise AIClientError(f"{api_name} 返回的不是合法 JSON。返回片段：{raw_text[:500]}") from exc
        if not isinstance(data, dict):
            raise AIClientError(f"{api_name} 返回格式异常，不是 JSON 对象。返回片段：{str(data)[:500]}")
        return self._extract_non_streaming(data, protocol=protocol, api_name=api_name)

    def _consume_sse(self, resp: Any, *, protocol: str) -> tuple[str, dict[str, Any]]:
        def line_iter():
            for raw_line in resp.iter_lines(decode_unicode=True):
                if self._closed:
                    raise AIClientError("AI 请求已取消。")
                if raw_line is not None:
                    yield raw_line

        return self._parse_sse_lines(line_iter(), protocol=protocol)

    def _parse_sse_lines(self, lines: Any, *, protocol: str) -> tuple[str, dict[str, Any]]:
        chunks: list[str] = []
        finish_reason = ""
        input_tokens = 0
        output_tokens = 0
        for line in lines:
            if self._closed:
                raise AIClientError("AI 请求已取消。")
            text_line = line.strip() if isinstance(line, str) else ""
            if not text_line or text_line.startswith(":") or text_line.startswith("event:"):
                continue
            if not text_line.startswith("data:"):
                continue
            data_str = text_line[5:].strip()
            if not data_str or data_str == "[DONE]":
                continue
            try:
                event = json.loads(data_str)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue

            if protocol == "chat_completions":
                usage = event.get("usage")
                if isinstance(usage, dict):
                    input_tokens = int(usage.get("prompt_tokens") or input_tokens)
                    output_tokens = int(usage.get("completion_tokens") or output_tokens)
                choices = event.get("choices")
                if isinstance(choices, list) and choices:
                    choice = choices[0] if isinstance(choices[0], dict) else {}
                    if choice.get("finish_reason"):
                        finish_reason = str(choice["finish_reason"])
                    delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
                    content = delta.get("content")
                    if isinstance(content, str):
                        chunks.append(content)
                    elif isinstance(choice.get("message"), dict) and isinstance(choice["message"].get("content"), str):
                        chunks.append(choice["message"]["content"])
            elif protocol == "anthropic":
                ev_type = str(event.get("type") or "")
                if ev_type == "content_block_delta":
                    delta = event.get("delta") if isinstance(event.get("delta"), dict) else {}
                    if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                        chunks.append(delta["text"])
                elif ev_type == "message_start":
                    msg = event.get("message") if isinstance(event.get("message"), dict) else {}
                    usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else {}
                    input_tokens = int(usage.get("input_tokens") or input_tokens)
                elif ev_type == "message_delta":
                    delta = event.get("delta") if isinstance(event.get("delta"), dict) else {}
                    if delta.get("stop_reason"):
                        finish_reason = str(delta["stop_reason"])
                    usage = event.get("usage") if isinstance(event.get("usage"), dict) else {}
                    output_tokens = int(usage.get("output_tokens") or output_tokens)
            elif protocol == "responses":
                ev_type = str(event.get("type") or "")
                if ev_type == "response.output_text.delta" and isinstance(event.get("delta"), str):
                    chunks.append(event["delta"])
                elif ev_type in {"response.completed", "response.incomplete"}:
                    resp_obj = event.get("response") if isinstance(event.get("response"), dict) else {}
                    usage = resp_obj.get("usage") if isinstance(resp_obj.get("usage"), dict) else {}
                    input_tokens = int(usage.get("input_tokens") or input_tokens)
                    output_tokens = int(usage.get("output_tokens") or output_tokens)
                    incomplete = resp_obj.get("incomplete_details") if isinstance(resp_obj.get("incomplete_details"), dict) else {}
                    finish_reason = str(incomplete.get("reason") or resp_obj.get("status") or finish_reason)
                    if not chunks:
                        extracted = self._extract_response_text(resp_obj)
                        if extracted:
                            chunks.append(extracted)
        return "".join(chunks), {
            "finish_reason": finish_reason,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
        }

    def _extract_non_streaming(self, data: dict[str, Any], *, protocol: str, api_name: str) -> tuple[str, dict[str, Any]]:
        if protocol == "chat_completions":
            try:
                choice = data["choices"][0]
                usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
                content = choice["message"]["content"]
                if isinstance(content, list):
                    content = "".join(str(item.get("text") or "") for item in content if isinstance(item, dict))
                return str(content or ""), {
                    "finish_reason": str(choice.get("finish_reason") or ""),
                    "input_tokens": int(usage.get("prompt_tokens") or 0),
                    "output_tokens": int(usage.get("completion_tokens") or 0),
                }
            except (KeyError, IndexError, TypeError) as exc:
                raise AIClientError(f"{api_name} 返回格式异常，程序没有找到正文内容。返回片段：{str(data)[:500]}") from exc
        if protocol == "anthropic":
            usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
            content = data.get("content")
            if not isinstance(content, list):
                raise AIClientError(f"{api_name} 返回格式异常，程序没有找到正文内容。返回片段：{str(data)[:500]}")
            text = "".join(
                str(item.get("text") or "")
                for item in content
                if isinstance(item, dict) and str(item.get("type") or "text") == "text"
            ).strip()
            return text, {
                "finish_reason": str(data.get("stop_reason") or ""),
                "input_tokens": int(usage.get("input_tokens") or 0),
                "output_tokens": int(usage.get("output_tokens") or 0),
            }
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        incomplete = data.get("incomplete_details") if isinstance(data.get("incomplete_details"), dict) else {}
        text = self._extract_response_text(data)
        if text is None:
            raise AIClientError(f"{api_name} 返回格式异常，程序没有找到正文内容。返回片段：{str(data)[:500]}")
        return text, {
            "finish_reason": str(incomplete.get("reason") or data.get("status") or ""),
            "input_tokens": int(usage.get("input_tokens") or 0),
            "output_tokens": int(usage.get("output_tokens") or 0),
        }

    def _request_once(
        self,
        *,
        requests_module: Any,
        method: str,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any] | None,
        connect_timeout: int,
        read_timeout: int,
        api_name: str,
    ) -> Any:
        if self._closed:
            raise AIClientError("AI 请求已取消。")
        session = self._get_session(requests_module)
        resp = None
        try:
            resp = session.request(
                method,
                url,
                headers=headers,
                json=payload,
                timeout=(connect_timeout, read_timeout),
                proxies=self._request_proxies(),
            )
            return resp
        except requests_module.exceptions.RequestException as exc:
            if self._closed:
                raise AIClientError("AI 请求已取消。") from exc
            raise AIClientError(self._friendly_request_error(exc, api_name, url, read_timeout)) from exc

    def _read_timeout(self, agent_name: str) -> int:
        return max(10, int(self.config.get("timeout", 300) or 300))

    def _temperature(self) -> float:
        raw = self.config.get("temperature")
        return 0.8 if raw is None else float(raw)

    def _effective_max_output_tokens(self, agent_name: str) -> int:
        default_budget = max(0, int(self.config.get("max_output_tokens", 0) or 0))
        if agent_name in {"writer", "reviser"}:
            long_budget = max(0, int(self.config.get("long_text_max_output_tokens", 0) or 0))
            return long_budget or default_budget
        return default_budget

    def _interruptible_sleep(self, delay: float) -> None:
        deadline = time.monotonic() + max(0.0, delay)
        while time.monotonic() < deadline:
            if self._closed:
                raise AIClientError("AI 请求已取消。")
            time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))

    def _resolve_api_key(self) -> str:
        return str(
            self.config.get("api_key")
            or os.getenv("NOVEL_AI_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or ""
        )

    @staticmethod
    def _import_requests() -> Any:
        try:
            import requests
        except ImportError as exc:
            raise AIClientError("缺少 requests，请先运行 pip install -r requirements.txt") from exc
        return requests

    @staticmethod
    def _retry_delay(attempt: int, response: Any | None) -> float:
        if response is not None:
            retry_after = response.headers.get("Retry-After")
            if retry_after:
                try:
                    return min(float(retry_after), 20.0)
                except ValueError:
                    pass
        return min(2.0 * (2 ** attempt), 20.0)

    def _request_proxies(self) -> dict[str, str] | None:
        proxy_url = str(self.config.get("proxy_url", "") or "").strip()
        if proxy_url:
            return {"http": proxy_url, "https": proxy_url}
        if self.config.get("use_system_proxy", False):
            return None
        return {}

    @staticmethod
    def _looks_like_html(response: Any) -> bool:
        content_type = str(getattr(response, "headers", {}).get("Content-Type", "") or "").lower()
        body = str(getattr(response, "text", "") or "").lstrip().lower()
        return "text/html" in content_type or body.startswith("<!doctype html") or body.startswith("<html")

    @staticmethod
    def _normalize_balance(data: dict[str, Any], source_url: str) -> dict[str, Any] | None:
        payload = data.get("data") if isinstance(data.get("data"), dict) else data
        balance_infos = payload.get("balance_infos")
        if isinstance(balance_infos, list):
            balances = []
            for item in balance_infos:
                if not isinstance(item, dict) or item.get("total_balance") in (None, ""):
                    continue
                balances.append(
                    {
                        "currency": str(item.get("currency") or "").upper(),
                        "total": str(item["total_balance"]),
                        "granted": str(item.get("granted_balance") or ""),
                        "topped_up": str(item.get("topped_up_balance") or ""),
                    }
                )
            if balances:
                return {
                    "supported": True,
                    "available": bool(payload.get("is_available", True)),
                    "balances": balances,
                    "source": source_url,
                    "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
        total_available = payload.get("total_available")
        if total_available not in (None, ""):
            return {
                "supported": True,
                "available": float(total_available) > 0,
                "balances": [
                    {
                        "currency": str(payload.get("currency") or "USD").upper(),
                        "total": str(total_available),
                        "granted": str(payload.get("total_granted") or ""),
                        "used": str(payload.get("total_used") or ""),
                    }
                ],
                "source": source_url,
                "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
        for key in ["available_balance", "remaining_balance", "total_balance", "balance"]:
            value = payload.get(key)
            if isinstance(value, (int, float, str)) and str(value).strip():
                return {
                    "supported": True,
                    "available": True,
                    "balances": [{"currency": str(payload.get("currency") or "").upper(), "total": str(value)}],
                    "source": source_url,
                    "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
        return None

    @staticmethod
    def _response_json(response: Any, api_name: str) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError as exc:
            raise AIClientError(f"{api_name} 返回的不是合法 JSON。返回片段：{response.text[:500]}") from exc
        if not isinstance(data, dict):
            raise AIClientError(f"{api_name} 返回格式异常，不是 JSON 对象。返回片段：{str(data)[:500]}")
        return data

    @staticmethod
    def _raise_for_status(response: Any, api_name: str) -> None:
        if response.status_code < 400:
            return
        body = response.text[:500]
        lower_body = body.lower()
        if response.status_code == 401:
            message = "API Key 无效或没有被服务接受"
        elif response.status_code == 403:
            message = "API Key 权限不足、账户被限制，或该模型不可用"
        elif response.status_code == 400 and ("not supported model" in lower_body or "model" in lower_body):
            message = "请求参数错误：当前 Base URL 不支持所填写的模型名称，请在设置中确认精确模型 ID"
        elif response.status_code == 400:
            message = "请求参数错误，请检查模型名称、Wire API、最大输出 Token、推理强度等配置"
        elif response.status_code == 404:
            message = "接口地址不存在，请检查 Base URL 和 Wire API 是否匹配"
        elif response.status_code == 408:
            message = "服务端等待超时"
        elif response.status_code == 429:
            if "concurrency limit" in lower_body or "concurrent" in lower_body:
                message = "账号并发请求数已满，请等待当前生成任务结束后重试"
            elif "insufficient" in lower_body or "quota" in lower_body or "balance" in lower_body:
                message = "账户额度或余额不足"
            else:
                message = "请求频率超过服务商限制，请稍后重试"
        elif response.status_code >= 500:
            message = "服务端或中转网关异常"
        else:
            message = "HTTP 请求失败"
        raise AIClientError(f"{api_name} 调用失败：{response.status_code}，{message}。返回片段：{body}")

    @staticmethod
    def _friendly_request_error(
        exc: Exception | None,
        api_name: str,
        url: str,
        timeout: int,
        *,
        agent_name: str = "",
    ) -> str:
        if exc is None:
            return f"{api_name} 调用失败：未知网络错误。"
        exc_name = exc.__class__.__name__
        detail = str(exc)
        lower_detail = detail.lower()
        if "proxy" in exc_name.lower() or "proxy" in lower_detail:
            reason = "代理连接失败。请检查代理设置或关闭“使用系统代理”。"
            advice = "请在设置页调整代理配置后重试。"
        elif "read timed out" in lower_detail or "readtimeout" in exc_name.lower():
            reason = f"读取超时（超时配置 {timeout} 秒）。"
            advice = (
                "可提高请求超时，或为审稿智能体选择响应更快的模型；正文和修订候选稿不会因此丢失。"
                if agent_name == "reviewer"
                else "请把超时时间调大、降低推理强度，或稍后重试。"
            )
        elif "connecttimeout" in exc_name.lower() or "timed out" in lower_detail:
            reason = "连接超时，未能连上 API 服务。"
            advice = "请检查网络、Base URL、代理设置，或稍后重试。"
        elif "ssl" in exc_name.lower() or "certificate" in lower_detail:
            reason = "SSL / 证书校验失败。"
            advice = "请检查系统时间、代理证书和 Base URL 是否正确。"
        elif "connection" in exc_name.lower() or "remote end closed" in lower_detail:
            reason = "连接被远端关闭，服务端或中转网关未返回完整响应。"
            advice = "请稍后重试；如果持续失败，请检查所配置的服务商状态或切换 Wire API。"
        else:
            reason = "网络请求失败。"
            advice = "请检查 Base URL、网络连接、代理设置和 API 服务状态。"
        return f"{api_name} 调用失败：{reason}\n请求地址：{url}\n建议：{advice}\n原始错误：{detail[:500]}"

    def _headers(self, api_key: str) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._protocol() == "anthropic":
            headers["x-api-key"] = api_key
            headers["anthropic-version"] = "2023-06-01"
        elif self.config.get("requires_openai_auth", True):
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    def _protocol(self) -> str:
        value = str(self.config.get("protocol") or "").strip().lower()
        return "anthropic" if value == "anthropic" else "openai_compatible"

    def _provider_name(self) -> str:
        return str(self.config.get("model_provider") or self.config.get("provider") or "").strip().lower()

    def _supports_response_format(self) -> bool:
        if self._response_format_override is not None:
            return self._response_format_override
        if "supports_response_format" in self.config:
            value = self.config.get("supports_response_format")
            if value is not None:
                return bool(value)
        return self._provider_name() not in {"deepseek"}

    def _supports_reasoning(self) -> bool:
        if "supports_reasoning" in self.config:
            value = self.config.get("supports_reasoning")
            if value is not None:
                return bool(value)
        return self._provider_name() in {"openai"}

    @staticmethod
    def _is_response_format_error(exc: Exception) -> bool:
        message = str(exc or "").lower()
        mentions_format = any(
            marker in message
            for marker in ("response_format", "json_object", "structured output", "response format", "json 格式")
        )
        mentions_unsupported = any(
            marker in message
            for marker in ("unsupported", "not support", "不支持", "unknown parameter", "无效参数")
        )
        return mentions_format and mentions_unsupported

    def _supports_response_storage_flag(self) -> bool:
        if "supports_response_storage_flag" in self.config:
            return bool(self.config.get("supports_response_storage_flag"))
        return self._provider_name() in {"openai"}

    @staticmethod
    def _extract_response_text(data: dict[str, Any]) -> str | None:
        output_text = data.get("output_text")
        if isinstance(output_text, str):
            return output_text
        chunks: list[str] = []
        for output in data.get("output", []) or []:
            for item in output.get("content", []) or []:
                if isinstance(item, dict):
                    text = item.get("text")
                    if isinstance(text, str):
                        chunks.append(text)
                    elif isinstance(item.get("output_text"), str):
                        chunks.append(item["output_text"])
        return "".join(chunks) if chunks else None
