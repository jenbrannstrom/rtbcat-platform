import { readFileSync } from 'node:fs';
import ts from 'typescript';
import type { DragEndEvent } from '@dnd-kit/core';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { groupCreativeIdsBySource } from '@/components/campaigns/group-creative-ids';

// Exercise the actual page handler with controlled mutation promises. No copy of
// its sequencing logic and no React renderer or real API/network are involved.
const page = readFileSync(new URL('../app/campaigns/page.tsx', import.meta.url), 'utf8');
const ast = ts.createSourceFile('page.tsx', page, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
let handlerSource = '';
function findHandler(node: ts.Node) {
  if (ts.isFunctionDeclaration(node) && node.name?.text === 'handleDragEnd') handlerSource = node.getText(ast);
  ts.forEachChild(node, findHandler);
}
findHandler(ast);
if (!handlerSource) throw new Error('Campaign drag handler was not found');
const handlerJs = ts.transpileModule(handlerSource, {
  compilerOptions: { target: ts.ScriptTarget.ES2020 },
}).outputText;

function setup(target: string | null = 'target', selected = ['b', 'a', 't', 'missing', 'a']) {
  const update = vi.fn<(variables: { id: string; data: object }) => Promise<unknown>>().mockResolvedValue({});
  const create = vi.fn<(variables: object) => Promise<unknown>>().mockResolvedValue({});
  const setSelectedIds = vi.fn();
  const setDraggedIds = vi.fn();
  const setActiveId = vi.fn();
  const handler = new Function(
    'campaigns', 'draggedIds', 'groupCreativeIdsBySource', 'updateMutation', 'createMutation',
    'setActiveId', 'setDraggedIds', 'setSelectedIds', `${handlerJs}\nreturn handleDragEnd;`,
  )([
    { id: 'first', creative_ids: ['a'] },
    { id: 'second', creative_ids: ['b', 'a'] },
    { id: 'target', creative_ids: ['t'] },
    { id: 'unassigned', creative_ids: ['missing'] },
  ], selected, groupCreativeIdsBySource, { mutateAsync: update }, { mutateAsync: create },
  setActiveId, setDraggedIds, setSelectedIds) as (event: DragEndEvent) => Promise<void>;
  const event: DragEndEvent = {
    activatorEvent: new Event('pointerup'),
    collisions: null,
    delta: { x: 0, y: 0 },
    active: {
      id: 'a', data: { current: { type: 'creative', clusterId: 'first' } },
      rect: { current: { initial: null, translated: null } },
    },
    over: target ? {
      id: target, data: { current: {} }, disabled: false,
      rect: { top: 0, left: 0, bottom: 0, right: 0, width: 0, height: 0 },
    } : null,
  };
  return { run: () => handler(event), event, update, create, setSelectedIds, setDraggedIds, setActiveId };
}

describe('campaign drag mutation boundary', () => {
  afterEach(() => vi.useRealTimers());

  it('removes sources in selection order, skips destination and unassigned, then adds the unchanged payload', async () => {
    const test = setup();
    await test.run();
    expect(test.update.mock.calls).toEqual([
      [{ id: 'second', data: { remove_creative_ids: ['b'] } }],
      [{ id: 'first', data: { remove_creative_ids: ['a', 'a'] } }],
      [{ id: 'target', data: { add_creative_ids: ['b', 'a', 't', 'missing', 'a'] } }],
    ]);
    expect(test.create).not.toHaveBeenCalled();
    expect(test.setSelectedIds).toHaveBeenCalledWith(new Set());
    expect(test.setDraggedIds).toHaveBeenCalledWith([]);
  });

  it('creates a new campaign only after every assigned source removal', async () => {
    const test = setup('new-campaign');
    await test.run();
    expect(test.update.mock.calls.map(([call]) => call.id)).toEqual(['second', 'first', 'target']);
    expect(test.create).toHaveBeenCalledWith({
      name: 'New Cluster (5)', creative_ids: ['b', 'a', 't', 'missing', 'a'],
    });
    expect(test.create.mock.invocationCallOrder[0]).toBeGreaterThan(test.update.mock.invocationCallOrder[2]);
  });

  it('moves to unassigned with removals only', async () => {
    const test = setup('unassigned');
    await test.run();
    expect(test.update.mock.calls.map(([call]) => call.id)).toEqual(['second', 'first', 'target']);
    expect(test.create).not.toHaveBeenCalled();
  });

  it.each([null, 'invalid', 'first'])('makes no mutations for cancelled, invalid or same-cluster drop %s', async target => {
    const test = setup(target);
    await test.run();
    expect(test.update).not.toHaveBeenCalled();
    expect(test.create).not.toHaveBeenCalled();
    expect(test.setSelectedIds).not.toHaveBeenCalled();
    expect(test.setDraggedIds).toHaveBeenCalledWith([]);
  });

  it('resolves a creative drop to its campaign and falls back to the active ID', async () => {
    const test = setup('creative-t', []);
    test.event.over!.data.current = { type: 'creative', clusterId: 'target' };
    await test.run();
    expect(test.update.mock.calls).toEqual([
      [{ id: 'first', data: { remove_creative_ids: ['a'] } }],
      [{ id: 'target', data: { add_creative_ids: ['a'] } }],
    ]);
  });

  it.each(['target', 'new-campaign'])('waits through simulated 5-second network latency before the next mutation (%s)', async target => {
    vi.useFakeTimers();
    const test = setup(target);
    test.update.mockImplementation(() => new Promise(resolve => setTimeout(resolve, 5000)));
    const pending = test.run();
    expect(test.update).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(4999);
    expect(test.update).toHaveBeenCalledTimes(1);
    expect(test.create).not.toHaveBeenCalled();
    expect(test.setSelectedIds).not.toHaveBeenCalled();
    await vi.runAllTimersAsync();
    await pending;
    expect(test.update).toHaveBeenCalledTimes(3);
    expect(test.setSelectedIds).toHaveBeenCalledWith(new Set());
  });

  it.each(['target', 'new-campaign'])('fails fast on a dropped removal without adding, creating or clearing selection (%s)', async target => {
    const test = setup(target);
    const dropped = new TypeError('Failed to fetch');
    test.update.mockResolvedValueOnce({}).mockRejectedValueOnce(dropped);
    await expect(test.run()).rejects.toBe(dropped);
    expect(test.update).toHaveBeenCalledTimes(2);
    expect(test.create).not.toHaveBeenCalled();
    expect(test.setSelectedIds).not.toHaveBeenCalled();
    expect(test.setDraggedIds).not.toHaveBeenCalled();
  });

  it.each(['target', 'new-campaign'])('preserves selection if the final add/create is rejected (%s)', async target => {
    const test = setup(target);
    const rejected = new Error('Forbidden');
    if (target === 'target') test.update.mockResolvedValueOnce({}).mockResolvedValueOnce({}).mockRejectedValueOnce(rejected);
    else test.create.mockRejectedValueOnce(rejected);
    await expect(test.run()).rejects.toBe(rejected);
    expect(test.setSelectedIds).not.toHaveBeenCalled();
    expect(test.setDraggedIds).not.toHaveBeenCalled();
  });
});
