import logging
from opentelemetry import trace
from opentelemetry._logs import set_logger_provider
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, ConsoleSpanExporter
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
from opentelemetry.sdk.resources import Resource

from typing import Sequence
from opentelemetry.sdk._logs import ReadableLogRecord
from opentelemetry.sdk._logs.export import LogRecordExporter, SimpleLogRecordProcessor, LogRecordExportResult

# Safe import for the Console Log Exporter depending on the installed SDK version
try:
    from opentelemetry.sdk._logs.export import ConsoleLogRecordExporter as ConsoleLogExporter
except ImportError:
    try:
        from opentelemetry.sdk._logs.export import ConsoleLogExporter
    except ImportError:
        # Minimal fallback class in case of import issues in standard library environments
        class ConsoleLogExporter(LogRecordExporter):
            def export(self, batch: Sequence[ReadableLogRecord]) -> LogRecordExportResult:
                for record in batch:
                    print(f"[OTel Log Fallback] {record}")
                return LogRecordExportResult.SUCCESS
            
            def shutdown(self) -> None:
                pass

def init_telemetry(service_name: str):
    """
    Initializes OTel Tracer and Logger providers using ConsoleExporters.
    Integrates Python's logging module so that log messages map directly to OTel logs.
    """
    resource = Resource.create({"service.name": service_name})
    
    # 1. Trace Setup
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    trace.set_tracer_provider(tracer_provider)
    
    # 2. Logs Setup
    logger_provider = LoggerProvider(resource=resource)
    logger_provider.add_log_record_processor(
        SimpleLogRecordProcessor(ConsoleLogExporter())
    )
    set_logger_provider(logger_provider)
    
    # 3. Python Logging Handler Setup
    handler = LoggingHandler(logger_provider=logger_provider)
    logging.basicConfig(level=logging.INFO)
    logging.getLogger().addHandler(handler)
    
    tracer = trace.get_tracer(service_name)
    logger = logging.getLogger(service_name)
    logger.setLevel(logging.INFO)
    
    return tracer, logger
