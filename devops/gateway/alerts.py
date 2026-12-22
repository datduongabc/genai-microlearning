"""Logs the provider refusals that last until someone acts: a wrong key (401) or an empty account (402).

The gateway goes on to the fallback route and logs nothing of its own, and the backend then sees the
fallback's answer or its timeout. On 2026-12-22 every chat ended as a timeout while OpenRouter was
answering 402. An alarm counts these lines (infra/terraform/monitoring.tf).

Other failures get a line too, without the word the alarm counts. Both name the request the backend was
serving (backend/app/log_context.py), so they can be read next to the backend's own lines."""

from litellm.integrations.custom_logger import CustomLogger


class RefusalLogger(CustomLogger):
    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):
        status = getattr(kwargs.get("exception"), "status_code", None)
        event = "llm_needs_attention" if status in (401, 402) else "llm_call_failed"
        sent = (kwargs.get("litellm_params") or {}).get("metadata") or {}
        ids = "".join(f" {name}={sent[name]}" for name in ("request_id", "job_id") if sent.get(name))
        print(f"{event} model={kwargs.get('model')} status={status}{ids}", flush=True)


refusals = RefusalLogger()
