/** Wire error envelope: `{ error, message, request_id, details }`. */
interface ErrorEnvelope {
  error?: unknown;
  message?: unknown;
  request_id?: unknown;
  details?: unknown;
}

export interface Cs2shErrorInit {
  status?: number;
  code?: string;
  requestId?: string;
  details?: unknown;
  retryAfter?: number;
  cause?: unknown;
}

/**
 * Base class of every error the SDK raises. An HTTP error maps by status to a
 * subclass ({@link ValidationError}, {@link AuthenticationError},
 * {@link PermissionDeniedError}, {@link NotFoundError}, {@link RateLimitError},
 * {@link ServerError}); any other status is a plain `Cs2shError` with `status`
 * set. {@link TransportError} covers requests that produced no usable
 * response, and {@link UsageError} a caller mistake caught before any I/O. A
 * caller's abort is the exception: it rejects with the caller's
 * `signal.reason`, not an SDK error.
 */
export class Cs2shError extends Error {
  /** HTTP status; `undefined` when no response arrived or the SDK raised it before any I/O. */
  readonly status: number | undefined;
  /** The body's `error` code (`validation_error`, `rate_limited`, ...); `undefined` when it had none. */
  readonly code: string | undefined;
  /** The body's `request_id`, else the `X-Request-ID` header. */
  readonly requestId: string | undefined;
  /** The body's `details`, unparsed. */
  readonly details: unknown;
  /** `details.code`, the granular reason (`unsupported_field`, `unknown_value`, ...). */
  readonly detailsCode: string | undefined;
  /** `details.field`, the request field the error is about. */
  readonly field: string | undefined;
  /** `details.allowed_values` (or the older `details.allowed`): the accepted values. */
  readonly allowedValues: string[] | undefined;
  /** The `Retry-After` header in whole seconds, when the response carried a parseable one. */
  readonly retryAfter: number | undefined;
  /** The underlying error, when one caused this. */
  declare readonly cause: unknown;
  /**
   * The merged result of the chunks that succeeded before a chunked call
   * failed, with its `meta`; `undefined` when no chunk had succeeded.
   */
  partial?: unknown;

  constructor(message: string, init: Cs2shErrorInit = {}) {
    super(message);
    Object.setPrototypeOf(this, new.target.prototype);
    this.name = "Cs2shError";
    this.status = init.status;
    this.code = init.code;
    this.requestId = init.requestId;
    this.details = init.details;
    const details = isRecord(init.details) ? init.details : {};
    this.detailsCode = nonEmptyString(details.code);
    this.field = nonEmptyString(details.field);
    this.allowedValues = stringArray(details.allowed_values) ?? stringArray(details.allowed);
    this.retryAfter = init.retryAfter;
    if (init.cause !== undefined) {
      (this as { cause?: unknown }).cause = init.cause;
    }
  }
}

/** HTTP 400. */
export class ValidationError extends Cs2shError {
  constructor(message: string, init?: Cs2shErrorInit) {
    super(message, init);
    this.name = "ValidationError";
  }
}

/** HTTP 401. */
export class AuthenticationError extends Cs2shError {
  constructor(message: string, init?: Cs2shErrorInit) {
    super(message, init);
    this.name = "AuthenticationError";
  }
}

/** HTTP 403: the plan does not include the route, or a live demo allowance is spent. */
export class PermissionDeniedError extends Cs2shError {
  constructor(message: string, init?: Cs2shErrorInit) {
    super(message, init);
    this.name = "PermissionDeniedError";
  }
}

/** HTTP 404. */
export class NotFoundError extends Cs2shError {
  constructor(message: string, init?: Cs2shErrorInit) {
    super(message, init);
    this.name = "NotFoundError";
  }
}

/** HTTP 429. */
export class RateLimitError extends Cs2shError {
  constructor(message: string, init?: Cs2shErrorInit) {
    super(message, init);
    this.name = "RateLimitError";
  }
}

/** HTTP 5xx. */
export class ServerError extends Cs2shError {
  constructor(message: string, init?: Cs2shErrorInit) {
    super(message, init);
    this.name = "ServerError";
  }
}

/**
 * The request produced no usable response: a network failure, a timeout, a
 * body that failed to decompress, or a 2xx body that is not a JSON object.
 * `cause` holds the underlying error; `status` is set only when a response
 * arrived. `code` is always `undefined`.
 */
export class TransportError extends Cs2shError {
  constructor(message: string, init: Omit<Cs2shErrorInit, "code"> = {}) {
    super(message, init);
    this.name = "TransportError";
  }
}

/**
 * A caller mistake caught without sending a request: no API key for an
 * endpoint that needs one, an item list that is empty once trimmed and
 * deduped, a `live.follow()` path that is not a live path, or a response type
 * with no rows table passed to `toRows()` or `toCsv()`.
 */
export class UsageError extends Cs2shError {
  constructor(message: string) {
    super(message);
    this.name = "UsageError";
  }
}

/** Response context that is not in the body. */
export interface HttpErrorContext {
  /** The `X-Request-ID` header, used when the body has no `request_id`. */
  requestId?: string;
  /** Parsed `Retry-After`, in seconds. */
  retryAfter?: number;
}

/** Map an HTTP error response to its typed error. */
export function mapHttpError(
  status: number,
  body: unknown,
  context: HttpErrorContext = {},
): Cs2shError {
  const envelope: ErrorEnvelope = isRecord(body) ? body : {};
  const code = nonEmptyString(envelope.error);
  const message =
    nonEmptyString(envelope.message)?.trim() || code || STATUS_TEXT[status] || `HTTP ${status}`;
  const init: Cs2shErrorInit = {
    status,
    code,
    requestId: nonEmptyString(envelope.request_id) ?? context.requestId,
    details: isRecord(envelope.details) ? envelope.details : undefined,
    retryAfter: context.retryAfter,
  };

  switch (status) {
    case 400:
      return new ValidationError(message, init);
    case 401:
      return new AuthenticationError(message, init);
    case 403:
      return new PermissionDeniedError(message, init);
    case 404:
      return new NotFoundError(message, init);
    case 429:
      return new RateLimitError(message, init);
    default:
      if (status >= 500 && status <= 599) {
        return new ServerError(message, init);
      }
      return new Cs2shError(message, init);
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function nonEmptyString(value: unknown): string | undefined {
  return typeof value === "string" && value.length > 0 ? value : undefined;
}

function stringArray(value: unknown): string[] | undefined {
  return Array.isArray(value) && value.every((v) => typeof v === "string")
    ? (value as string[])
    : undefined;
}

const STATUS_TEXT: Record<number, string> = {
  400: "Bad Request",
  401: "Unauthorized",
  403: "Forbidden",
  404: "Not Found",
  405: "Method Not Allowed",
  408: "Request Timeout",
  413: "Payload Too Large",
  429: "Too Many Requests",
  500: "Internal Server Error",
  502: "Bad Gateway",
  503: "Service Unavailable",
  504: "Gateway Timeout",
};
