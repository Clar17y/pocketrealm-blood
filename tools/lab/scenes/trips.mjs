// Explorations one after the other, on both sites: by somebody alone and by a member of a guild, with 100, 1,000 and 2,500
// turns. After a run with `--late`, packets.py tells how often each one has waited for the database.
import { check, guild, place, player, sql } from '../world.mjs'

const now = () => performance.timeOrigin + performance.now()

export default async () => {
  const forest = await place('Forest Edge')
  const strong = { zone: 'Forest Edge', level: 60, turns: 90000 }
  const seen = []
  for (const site of ['a', 'b']) {
    const alone = await player(site, { ...strong, name: 'Alone' })
    const members = [await player(site, { ...strong, name: 'Chief' }), await player(site, { ...strong, name: 'Mate' })]
    await sql(`UPDATE players SET attributes='{"vitality":100,"strength":60}' WHERE id = ANY($1)`, [alone, ...members].map(me => me.id))
    await guild(members)
    for (const [who, me] of [['alone', alone], ['guild', members[1]]]) for (const turns of [100, 1000, 2500]) for (let i = 0; i < 5; i++) {
      // Everybody starts well, and no event changes the fights.
      await sql("UPDATE world_events SET status='expired' WHERE status='active' AND type<>'boss'")
      await sql('UPDATE players SET current_hp=600, last_hp_regen_at=now(), is_recovering=false, recovery_cost=NULL WHERE id=$1', me.id)
      await sql('UPDATE turn_banks SET current_turns=10000, regen_progress=0, last_regen_at=now() WHERE player_id=$1', me.id)
      const begin = now()
      const { status } = await me.ask(site, 'POST', '/exploration/start', { zoneId: forest, turns })
      seen.push({ site, who, turns, status, begin, end: now() })
    }
  }
  check('explorations', seen.every(one => one.status === 200), seen)
}
