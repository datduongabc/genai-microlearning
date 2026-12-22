"""Logs the provider refusals that last until someone acts: a wrong key (401) or an empty account (402).

The gateway goes on to the fallback route and logs nothing of its own, and the backend then sees the
fallback's answer or its timeout. On 2026-12-22 every chat ended as a timeout while OpenRouter was
answering 402. An alarm counts these lines (infra/terraform/monitoring.tf)."""

from litellm.integrations.custom_logger import CustomLogger


class RefusalLogger(CustomLogger):
    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):
        status = getattr(kwargs.get("exception"), "status_code", None)
        if status in (401, 402):
            print(f"llm_needs_attention model={kwargs.get('model')} status={status}", flush=True)


refusals = RefusalLogger()
