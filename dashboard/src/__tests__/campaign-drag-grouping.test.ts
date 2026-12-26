import { describe, expect, it } from 'vitest';
import { groupCreativeIdsBySource } from '@/components/campaigns/group-creative-ids';

describe('campaign drag source grouping', () => {
  const campaigns = [
    { id: 'first', creative_ids: [1, '01', 'shared', 'shared'] },
    { id: 'second', creative_ids: ['shared', '2'] },
    { id: 'target', creative_ids: ['3'] },
  ];

  it('preserves first ownership, string comparison, payload types, duplicates and selection order', () => {
    const selected = ['2', 'missing', 1, 'shared', '01', '1', '2', '3'];
    expect([...groupCreativeIdsBySource(campaigns, selected)]).toEqual([
      ['second', ['2', '2']],
      ['unassigned', ['missing']],
      ['first', [1, 'shared', '01', '1']],
      ['target', ['3']],
    ]);
    expect(selected).toEqual(['2', 'missing', 1, 'shared', '01', '1', '2', '3']);
    expect(campaigns[0].creative_ids).toEqual([1, '01', 'shared', 'shared']);
  });

  it.each([1, '1', '01', 'shared', 'missing', '3'])('handles a single selection %s consistently', id => {
    const expected = id === 'missing' ? 'unassigned' : id === '3' ? 'target' : 'first';
    expect([...groupCreativeIdsBySource(campaigns, [id])]).toEqual([[expected, [id]]]);
  });

  it('handles empty inputs and reserved-looking string keys', () => {
    expect([...groupCreativeIdsBySource(campaigns, [])]).toEqual([]);
    expect([...groupCreativeIdsBySource([], ['a', 'b'])]).toEqual([['unassigned', ['a', 'b']]]);
    expect([...groupCreativeIdsBySource([
      { id: 'unassigned', creative_ids: ['a'] },
      { id: 'other', creative_ids: ['a', '__proto__', 'constructor'] },
    ], ['a', '__proto__', 'constructor'])]).toEqual([
      ['unassigned', ['a']], ['other', ['__proto__', 'constructor']],
    ]);
  });

  it('agrees with the original lookup semantics on deterministic overlapping memberships', () => {
    let seed = 42;
    const random = () => (seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0);
    for (let run = 0; run < 100; run++) {
      const memberships = Array.from({ length: random() % 12 }, (_, i) => ({
        id: `campaign-${i % 5}`,
        creative_ids: Array.from({ length: random() % 30 }, () =>
          random() % 2 ? String(random() % 60) : random() % 60),
      }));
      const selected = Array.from({ length: random() % 30 }, () =>
        random() % 2 ? String(random() % 80) : random() % 80);
      const expected = new Map<string, (string | number)[]>();
      for (const id of selected) {
        const source = memberships.find(c => c.creative_ids.map(String).includes(String(id)))?.id ?? 'unassigned';
        if (!expected.has(source)) expected.set(source, []);
        expected.get(source)!.push(id);
      }
      expect([...groupCreativeIdsBySource(memberships, selected)]).toEqual([...expected]);
    }
  });

  it('bounds a 100,000-creative account to one membership scan, including missing IDs', () => {
    let visits = 0;
    const huge = Array.from({ length: 100 }, (_, i) => ({
      id: `campaign-${i}`,
      creative_ids: new Proxy(Array.from({ length: 1000 }, (_, j) => i * 1000 + j), {
        get(target, property, receiver) {
          if (typeof property === 'string' && /^\d+$/.test(property)) visits++;
          return Reflect.get(target, property, receiver);
        },
      }),
    }));
    const selected = Array.from({ length: 1000 }, (_, i) => String(99_000 + i));
    selected.push('missing');
    expect([...groupCreativeIdsBySource(huge, selected)]).toEqual([
      ['campaign-99', selected.slice(0, -1)], ['unassigned', ['missing']],
    ]);
    expect(visits).toBe(100_000);
  });

  it('stops scanning when early selections have all been found', () => {
    const later = { id: 'later', get creative_ids(): string[] { throw new Error('unnecessary scan'); } };
    expect([...groupCreativeIdsBySource([campaigns[0], later], ['1', '01'])])
      .toEqual([['first', ['1', '01']]]);
  });
});
