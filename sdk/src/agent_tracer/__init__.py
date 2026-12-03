"""Agent Tracer SDK — lightweight tracing for AI agents.

Quick start:

    from agent_tracer import AgentTracer

    tracer = AgentTracer(api_key="at_…", base_url="http://localhost:8000")

    with tracer.trace("support-run", session_id="user-42"):
        with tracer.agent("router"):
            with tracer.llm(model="claude-opus-5", messages=msgs) as llm:
                reply = call_model(msgs)
                llm.set_output(reply).set_usage(input_tokens=812, output_tokens=310)
"""

from .api import ApiError
from .client import AgentTracer, current_span, current_trace
from .datasets import Dataset, DatasetItem
from .experiments import ExperimentResult, evaluator
from .ids import new_span_id, new_trace_id
from .instrument import (
    AgentTracerCallbackHandler,
    InstrumentationHandle,
    instrument_anthropic,
    instrument_google_genai,
    instrument_mcp_tool,
    instrument_openai,
)
from .redact import default_redactor
from .spans import SpanHandle, TraceHandle

__version__ = "0.1.0"

__all__ = [
    "AgentTracer",
    "AgentTracerCallbackHandler",
    "ApiError",
    "Dataset",
    "DatasetItem",
    "ExperimentResult",
    "InstrumentationHandle",
    "SpanHandle",
    "TraceHandle",
    "__version__",
    "current_span",
    "current_trace",
    "default_redactor",
    "evaluator",
    "instrument_anthropic",
    "instrument_google_genai",
    "instrument_mcp_tool",
    "instrument_openai",
    "new_span_id",
    "new_trace_id",
]
