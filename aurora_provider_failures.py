"""Bounded provider failure evidence, never a retry policy or command source.

Only structured provider fields classify overload. Model prose, error messages,
credentials, response bodies and output text are never part of this record.
"""
from dataclasses import dataclass

SCHEMA = 'aurora_provider_failure_v1'
TRANSPORTS = {'chatgpt_subscription', 'api_http', 'unknown'}
STAGES = {'inference', 'preflight', 'unknown'}
BOUNDARIES = {'http_error', 'error', 'response.failed', 'response.incomplete', 'network', 'unknown'}
CODES = {'server_is_overloaded', 'rate_limit_exceeded', 'insufficient_quota',
         'invalid_api_key', 'invalid_token', 'token_expired', 'authentication_error',
         'permission_denied', 'model_not_found', 'context_length_exceeded',
         'connect_timeout', 'read_timeout', 'tls_error', 'stream_interrupted', 'network_error', 'unknown'}
AUTH_CODES = {'invalid_api_key', 'invalid_token', 'token_expired', 'authentication_error', 'permission_denied'}


@dataclass(frozen=True)
class ProviderFailure:
    transport: str = 'unknown'
    stage: str = 'unknown'
    boundary: str = 'unknown'
    code: str = 'unknown'
    http_status: int | None = None
    partial_output_observed: bool | None = None

    def __post_init__(self):
        if (self.transport not in TRANSPORTS or self.stage not in STAGES or self.boundary not in BOUNDARIES
                or self.code not in CODES or (self.http_status is not None and
                (type(self.http_status) is not int or not 100 <= self.http_status <= 599))
                or (self.partial_output_observed is not None and type(self.partial_output_observed) is not bool)):
            raise ValueError('Invalid provider failure evidence.')

    @property
    def category(self):
        if self.http_status in {401, 403} or self.code in AUTH_CODES:
            return 'authentication'
        if self.http_status == 429 or self.code in {'rate_limit_exceeded', 'insufficient_quota'}:
            return 'rate_or_quota'
        if self.code == 'server_is_overloaded':
            return 'overload'
        if self.boundary == 'network':
            return 'network'
        return 'provider_error' if self.boundary != 'unknown' else 'unknown'

    @property
    def overload_candidate(self):
        """Evidence only; task/generation/budgets/frame/model checks are still required."""
        return (self.transport in {'chatgpt_subscription', 'api_http'} and self.stage == 'inference' and self.category == 'overload'
                and self.partial_output_observed is False
                and ((self.boundary == 'http_error' and self.http_status in {500, 502, 503})
                     or (self.boundary in {'error', 'response.failed'} and self.http_status == 200)))

    def snapshot(self):
        return dict(schema=SCHEMA, transport=self.transport, stage=self.stage, boundary=self.boundary,
                    code=self.code, http_status=self.http_status, partial_output_observed=self.partial_output_observed,
                    category=self.category, overload_candidate=self.overload_candidate,
                    automatic_retry=False)


def failure_from_wire(value):
    """Validate child/saved evidence exactly; never trust supplied derived flags."""
    if not isinstance(value, dict) or value.get('schema') != SCHEMA:
        return None
    try:
        result = ProviderFailure(**{key: value[key] for key in
            ('transport', 'stage', 'boundary', 'code', 'http_status', 'partial_output_observed')})
        return result if value == result.snapshot() else None
    except (ValueError, TypeError, KeyError):
        return None


def failure_snapshot(value):
    failure = value if isinstance(value, ProviderFailure) else failure_from_wire(value)
    return failure.snapshot() if failure is not None else {}


def exception_failure(error):
    """Text-only exceptions remain unclassified, even if they mention overload."""
    value = getattr(error, 'provider_failure', None)
    return value if isinstance(value, ProviderFailure) else None


def provider_failure(*, code=None, **fields):
    return ProviderFailure(code=code if isinstance(code, str) and code in CODES else 'unknown', **fields)


def http_failure(response, *, transport='api_http', stage='inference'):
    code = None
    try:
        body = response.json()
        error = body.get('error') if isinstance(body, dict) else None
        if isinstance(error, dict):
            code = error.get('code')
    except (ValueError, TypeError, AttributeError):
        pass
    status = getattr(response, 'status_code', None)
    status = status if type(status) is int and 100 <= status <= 599 else None
    return provider_failure(code=code, transport=transport, stage=stage, boundary='http_error',
                            http_status=status, partial_output_observed=False if status and status >= 400 else None)
