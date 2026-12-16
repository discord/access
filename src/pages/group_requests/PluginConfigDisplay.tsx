/**
 * Read-only display of an app-group-lifecycle plugin's group or app configuration,
 * labeled by the plugin's config property display names (falling back to the raw
 * key). Renders nothing when there is no configuration to show.
 *
 * When `previousConfiguration` is supplied, changed values are shown as
 * old → new (strikethrough old value) to match the other resolved fields.
 */

import * as React from 'react';
import Typography from '@mui/material/Typography';

import {
  useAppGroupLifecyclePluginAppConfigProps,
  useAppGroupLifecyclePluginGroupConfigProps,
} from '../../api/apiComponents';
import {pluginConfigRows} from './pluginConfig';
import {formatPluginValue} from '../../helpers';

interface PluginConfigDisplayProps {
  pluginId: string;
  configuration: Record<string, unknown>;
  /** Prior config to diff against (e.g. requested, when showing the applied config). */
  previousConfiguration?: Record<string, unknown> | null;
  /** Optional heading rendered above the values (e.g. "Plugin Configuration"). */
  label?: string;
  /** Whether `configuration` is the plugin's group config (the default) or its app config. */
  entityType?: 'app' | 'group';
}

export default function PluginConfigDisplay({
  pluginId,
  configuration,
  previousConfiguration,
  label,
  entityType = 'group',
}: PluginConfigDisplayProps) {
  const useConfigProps =
    entityType === 'app' ? useAppGroupLifecyclePluginAppConfigProps : useAppGroupLifecyclePluginGroupConfigProps;
  const {data: configProps} = useConfigProps({pathParams: {pluginId}}, {enabled: !!pluginId});

  // Only show fields that carry a value; an empty config renders nothing so
  // callers don't need to guard on it.
  const rows = pluginConfigRows(configuration, previousConfiguration);
  if (rows.length === 0) {
    return null;
  }

  return (
    <>
      {label && (
        <Typography variant="body2" sx={{mt: 0.5}}>
          <b>{label}:</b>
        </Typography>
      )}
      {rows.map(({key, value, changed, from}) => {
        const prop = configProps?.[key];
        return (
          <Typography variant="body2" key={key} sx={{pl: label ? 2 : 0}}>
            <b>{prop?.display_name ?? key}:</b>{' '}
            {changed ? (
              <>
                <span style={{textDecoration: 'line-through'}}>
                  {from === undefined || from === '' ? '—' : formatPluginValue(from)}
                </span>
                {' → '}
                {String(value)}
              </>
            ) : (
              String(value)
            )}
          </Typography>
        );
      })}
    </>
  );
}
