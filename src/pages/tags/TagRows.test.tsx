import {describe, expect, it, vi} from 'vitest';
import {render, screen, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {MemoryRouter} from 'react-router-dom';

import {OktaGroupTagMapDetail, TagDetail} from '../../api/apiSchemas';
import {TaggedGroupRows} from './TagRows';

const TAG = {id: 't1', name: 'prod-access'} as TagDetail;
const DIRECT = {
  created_at: null,
  active_group: {id: 'g1', name: 'Prod-Kubernetes-Admins', type: 'okta_group', description: 'Cluster admins.'},
} as OktaGroupTagMapDetail;
const VIA_APP = {
  created_at: null,
  active_app_tag_mapping: {created_at: null},
  active_group: {id: 'g2', name: 'App-Kubecost-Viewers', type: 'app_group', app: {id: 'a1', name: 'Kubecost'}},
} as OktaGroupTagMapDetail;
// Tagged through an app whose name didn't come back with the group.
const VIA_UNNAMED_APP = {
  created_at: null,
  active_app_tag_mapping: {created_at: null},
  active_group: {id: 'g3', name: 'App-Billing-Viewers', type: 'app_group'},
} as OktaGroupTagMapDetail;

function renderRows(canRemove: boolean, onRemove = vi.fn(), items = [DIRECT, VIA_APP]) {
  render(
    <MemoryRouter>
      <TaggedGroupRows tag={TAG} items={items} canRemove={canRemove} onRemove={onRemove} />
    </MemoryRouter>,
  );
  return onRemove;
}

describe('TaggedGroupRows', () => {
  it('asks before taking the tag off a directly tagged group', async () => {
    const onRemove = renderRows(true);
    await userEvent.click(screen.getByRole('button', {name: /Prod-Kubernetes-Admins/}));
    expect(screen.getByText('Cluster admins.')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', {name: 'Remove tag'}));
    expect(onRemove).not.toHaveBeenCalled();
    expect(screen.getByRole('group')).toHaveTextContent('Remove tag prod-access from Prod-Kubernetes-Admins?');
    await userEvent.click(screen.getByRole('button', {name: 'Remove tag'}));
    expect(onRemove).toHaveBeenCalledWith(DIRECT);
  });

  it('says why taking the tag off failed, and keeps the question to try again', async () => {
    const onRemove = renderRows(true, vi.fn().mockRejectedValue({status: 'unknown', payload: 'Tag is in use'}));
    await userEvent.click(screen.getByRole('button', {name: /Prod-Kubernetes-Admins/}));
    await userEvent.click(screen.getByRole('button', {name: 'Remove tag'}));
    await userEvent.click(within(screen.getByRole('group')).getByRole('button', {name: 'Remove tag'}));
    expect(onRemove).toHaveBeenCalledWith(DIRECT);
    expect(await screen.findByRole('alert')).toHaveTextContent('Tag is in use');
    expect(within(screen.getByRole('group')).getByRole('button', {name: 'Remove tag'})).toBeEnabled();
  });

  it('puts the keyboard back on Remove tag when the question is cancelled', async () => {
    renderRows(true);
    await userEvent.click(screen.getByRole('button', {name: /Prod-Kubernetes-Admins/}));
    await userEvent.click(screen.getByRole('button', {name: 'Remove tag'}));
    await userEvent.click(screen.getByRole('button', {name: 'Cancel'}));
    expect(screen.getByRole('button', {name: 'Remove tag'})).toHaveFocus();
  });

  it('points a group tagged through its app to the app instead', async () => {
    renderRows(true);
    await userEvent.click(screen.getByRole('button', {name: /App-Kubecost-Viewers/}));
    expect(screen.getByText(/To remove it, remove the tag from the app/)).toHaveTextContent(
      'To remove it, remove the tag from the app Kubecost.',
    );
    expect(screen.getByRole('link', {name: 'Kubecost'})).toHaveAttribute('href', '/apps/Kubecost');
    expect(screen.queryByRole('button', {name: 'Remove tag'})).not.toBeInTheDocument();
  });

  it("goes by the tag's mapping, not the app's name, to tell a group tagged through its app", async () => {
    renderRows(true, vi.fn(), [VIA_UNNAMED_APP]);
    await userEvent.click(screen.getByRole('button', {name: /App-Billing-Viewers/}));
    expect(screen.getByText('To remove it, remove the tag from its app.')).toBeInTheDocument();
    expect(screen.queryByRole('button', {name: 'Remove tag'})).not.toBeInTheDocument();
  });

  it('offers no removal to anyone but an admin', async () => {
    renderRows(false);
    await userEvent.click(screen.getByRole('button', {name: /Prod-Kubernetes-Admins/}));
    expect(screen.queryByRole('button', {name: 'Remove tag'})).not.toBeInTheDocument();
  });
});
