export interface AccessConfig {
  ACCESS_TIME_LABELS: Record<string, string>;
  DEFAULT_ACCESS_TIME: string;
  DEFAULT_OWNERSHIP_ACCESS_TIME: string;
  NAME_VALIDATION_PATTERN: string;
  NAME_VALIDATION_ERROR: string;
  IDP_NAME: string;
  IDP_USER_URL_TEMPLATE: string;
  IDP_GROUP_URL_TEMPLATE: string;
}

// use the globally-injected ACCESS_CONFIG from src/globals.d.ts, typed to AccessConfig interface
// see src/config/config.default.json for the default config
const accessConfig: AccessConfig = ACCESS_CONFIG as AccessConfig;

export default accessConfig;

/** The two-week length, in seconds, as an `ACCESS_TIME_LABELS` key. */
export const TWO_WEEKS_ACCESS_TIME = '1209600';

/**
 * The access-time label a request form starts on.
 *
 * Ownership and membership have separate defaults so an operator can start ownership
 * requests on a longer duration than membership requests. A tag time limit still narrows
 * the choice once the form knows which group the request is for.
 *
 * Some forms offer a fixed list of lengths rather than `ACCESS_TIME_LABELS`, so the
 * configured default may not be one of their options; a select given a value it doesn't
 * offer renders blank. Those forms pass their list as `offered`, and get two weeks, the
 * length they start on otherwise, when the configured default isn't in it.
 *
 * @param owner Whether the request is for ownership rather than membership.
 * @param offered The lengths the form offers, keyed like `ACCESS_TIME_LABELS`.
 * @returns `DEFAULT_OWNERSHIP_ACCESS_TIME` for ownership or `DEFAULT_ACCESS_TIME` for
 *   membership when `offered` has it, and `TWO_WEEKS_ACCESS_TIME` otherwise.
 */
export function defaultRequestAccessTime(
  owner: boolean,
  offered: Record<string, string> = accessConfig.ACCESS_TIME_LABELS,
): string {
  const configured = owner ? accessConfig.DEFAULT_OWNERSHIP_ACCESS_TIME : accessConfig.DEFAULT_ACCESS_TIME;
  return configured in offered ? configured : TWO_WEEKS_ACCESS_TIME;
}

export const appName = APP_NAME;
export const requireDescriptions = REQUIRE_DESCRIPTIONS;
export const requireRequestReasons = REQUIRE_REQUEST_REASONS;
