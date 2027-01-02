"""What Rattle's code says differently before it is carried over, because Blood has no word for what stands there.

Each old text has to be there exactly once, or as often as a third entry says. A function that is called here and not in
Rattle stands in `by_hand`; the line with its head tells the translation about its types.
"""

ONLINE = "realm/online/"

EDITS = {
    ONLINE + "app/src/entry.rt": [
        # Functions that can fail can't stand in a list. The owners are asked one after another.
        ("""fn action(parts: &[Part], route: &Route,""", """fn action(route: &Route,"""),
        ("""    if let Some(part) = parts.iter().find(|part| (part.handles)(route)) {
        if let Some(action) = (part.route)(route, &input, claims, id, seed)? { return Ok(action); }
    }
""", ""),
        ("let act = action(PARTS, a.route,", "let act = action(a.route,"),
        # Blood doesn't let a borrowed text go to a function that keeps a copy.
        ("""            let sender = a.claims.as_ref().ok_or_else(internal)?;
            return Ok(Dispatch::Do(onlinehall::refused_log(sender, guild,""", """            let guild = guild.clone();
            let sender = a.claims.as_ref().ok_or_else(internal)?;
            return Ok(Dispatch::Do(onlinehall::refused_log(sender, &guild,"""),
    ],
    ONLINE + "parts/office/src/admin.rt": [
        # The answers of the last ten minutes belong to a service.
        ("""        if let Ok(cache) = BALANCES.lock() {
            if let Some((when, answer)) = cache.as_ref().and_then(|entries| entries.get(period)) {
                if tx.now >= *when && tx.now.saturating_sub(*when) < 600_000 { return Ok(answer.clone()); }
            }
        }
""", """        if let Some(answer) = kept_balance(period, tx.now) { return Ok(answer); }
"""),
        ("""        if let Ok(mut cache) = BALANCES.lock() {
            cache.get_or_insert_with(BTreeMap::new).insert(period.to_string(), (tx.now, answer.clone()));
        }
""", """        keep_balance(period, tx.now, &answer);
"""),
        ("""// One response per validated period. Never hold the process lock while querying the database.
""", """fn kept_balance(period: &str, now: u64) -> Option<Done> { None }
fn keep_balance(period: &str, now: u64, answer: &Done) {}

// One response per validated period. Never hold the process lock while querying the database.
"""),
        # A guard can't turn whole numbers into fractions.
        ("""            (Some(exp), Json::Number(n)) if *n == f64::from(*exp) => {}
""", """            (Some(exp), Json::Number(n)) => if *n != f64::from(*exp) { return None; },
"""),
        # Nobody records so many samples in a minute that this needs 128 bits.
        ("(u128::from(p).saturating_mul(sorted.len() as u128).saturating_add(99) / 100) as usize",
         "(u64::from(p).saturating_mul(sorted.len() as u64).saturating_add(99) / 100) as usize"),
    ],
    ONLINE + "parts/battle/src/session.rt": [
        ("""        let [vitality, strength, dexterity, intelligence, luck, evasion] = array(&base, "attributes")?;
        let stats = attributes::Stats { vitality, strength, dexterity, intelligence, luck, evasion };
        let [melee, ranged, magic, broken] = array(&base, "skills")?;
""", """        let a = array::<6>(&base, "attributes")?;
        let stats = attributes::Stats { vitality: a[0], strength: a[1], dexterity: a[2], intelligence: a[3], luck: a[4], evasion: a[5] };
        let skills = array::<4>(&base, "skills")?;
        let (melee, ranged, magic, broken) = (skills[0], skills[1], skills[2], skills[3]);
"""),
        ('&array(&base, "worn")?', '&array::<12>(&base, "worn")?'),
        ("""padded(&base, "stock")?);
        let enter""", """padded::<17>(&base, "stock")?);
        let enter"""),
    ],
    ONLINE + "parts/battle/src/templates.rt": [
        ("""        for id in std::iter::once(&slot.action_id).chain(&slot.then_action_id) {
            if rotations::lookup(id) >= rotations::COUNT {
                return Some(api::refusal(400, "UNKNOWN_ACTION", &format!("Unknown action '{id}'")));
            }
            if !fighters::available(id) && !unlocked.contains(id) {
                return Some(api::refusal(400, "ACTION_UNAVAILABLE", &format!("Action '{id}' is not available")));
            }
        }
    }
    slots.iter().any(|s| s.sort_order == UNFIT).then(invalid)
}
""", """        if let Some(refusal) = check_action(&slot.action_id, unlocked) { return Some(refusal); }
        if let Some(id) = &slot.then_action_id {
            if let Some(refusal) = check_action(id, unlocked) { return Some(refusal); }
        }
    }
    slots.iter().any(|s| s.sort_order == UNFIT).then(invalid)
}

fn check_action(id: &String, unlocked: &[String]) -> Option<Refusal> {
    if rotations::lookup(id) >= rotations::COUNT {
        return Some(api::refusal(400, "UNKNOWN_ACTION", &format!("Unknown action '{id}'")));
    }
    if !fighters::available(id) && !unlocked.contains(id) {
        return Some(api::refusal(400, "ACTION_UNAVAILABLE", &format!("Action '{id}' is not available")));
    }
    None
}
"""),
    ],
    ONLINE + "parts/world/src/action.rt": [
        ("""                    added.sort_by_key(|item| {
                        let id = text(item, "id").ok();
                        ids.new_item_ids.iter().position(|s| Some(s.as_str()) == id).unwrap_or(usize::MAX)
                    });
""", """                    added.sort_by_key(|item| grant_place(item, &ids.new_item_ids));
"""),
        ("""use super::*;

impl World {
""", """use super::*;

/// The place of an item among the grants. One that isn't granted comes last.
fn grant_place(item: &Json, ids: &[String]) -> usize {
    let Ok(id) = text(item, "id") else { return usize::MAX };
    ids.iter().position(|s| s.as_str() == id).unwrap_or(usize::MAX)
}

impl World {
"""),
    ],
    ONLINE + "door/src/wire.rt": [
        ("pub fn write(&self, answer: &Answer, last: bool, rest: u64) -> Vec<u8> {",
         "pub fn write(&self, answer: &Answer, last: bool, rest: u64, now: u64) -> Vec<u8> {"),
        ("        let now = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).map_or(0, |d| d.as_secs());\n", ""),
    ],
    # A piece that may be missing is a copy in Blood, one that is always there isn't.
    ONLINE + "words/src/body.rt": [
        ("out.extend_from_slice(rest.get(..take).ok_or(400u16)?);", "out.extend_from_slice(&rest[..take]);"),
        ("rest = rest.get(take..).ok_or(400u16)?;", "rest = &rest[take..];"),
    ],
    # Here a sorted list would become too long. So these two have a type of their own, and `by_hand` says what is in it.
    ONLINE + "link/src/queue.rt": [
        ("    keys: BTreeSet<Vec<u8>>,\n", "    keys: Keys,\n"),
        ("pub fn deletes(", """#[derive(Default)]
struct Keys {}

impl Keys {
    fn len(&self) -> usize { 0 }
    fn is_empty(&self) -> bool { true }
    fn contains(&self, key: &[u8]) -> bool { true }
    fn insert(&mut self, key: Vec<u8>) {}
    fn pop_first(&mut self) -> Option<Vec<u8>> { None }
}

pub fn deletes("""),
        # What a condition takes out is a copy in Blood.
        ("while words.len() <= BATCH_KEYS && let Some(key) = self.keys.pop_first() { words.push(key); }",
         """while words.len() <= BATCH_KEYS {
                let Some(key) = self.keys.pop_first() else { break };
                words.push(key);
            }"""),
        ("while batch.len() < BATCH && bytes < BATCH_BYTES && let Some((since, words)) = self.take() {\n",
         "while batch.len() < BATCH && bytes < BATCH_BYTES {\n            let Some((since, words)) = self.take() else { break };\n"),
    ],
    ONLINE + "limits/src/lib.rt": [
        ("    windows: BTreeMap<u128, Window>,\n", "    windows: Windows,\n"),
        ("windows: BTreeMap::new()", "windows: Windows::default()"),
        ("group.windows.get(&ip).copied()", "group.windows.get(&ip)"),
        ("""#[derive(Drop)]
struct Group {
""", """#[derive(Default)]
struct Windows {}

impl Windows {
    fn len(&self) -> usize { 0 }
    fn get(&self, ip: &u128) -> Option<Window> { None }
    fn insert(&mut self, ip: u128, window: Window) {}
    fn remove(&mut self, ip: &u128) {}
}

#[derive(Drop)]
struct Group {
"""),
    ],
    ONLINE + "live/src/chat.rt": [
        ("""fn authenticate(""", """/// What stands between the first and the second dot.
fn middle(token: &[u8]) -> Option<&[u8]> {
    let from = token.iter().position(|b| *b == b'.')?;
    let rest = token.get(from.saturating_add(1)..)?;
    let end = rest.iter().position(|b| *b == b'.').unwrap_or(rest.len());
    rest.get(..end)
}

fn authenticate("""),
        ("token.split(|b| *b == b'.').nth(1)?", "middle(token)?"),
        ("let seconds: u64 = (*end).cast();", "let seconds: u64 = *end as u64;"),
    ],
    # A link that is about to change is taken out of its session. It has to be back when the session goes on.
    ONLINE + "live/src/transport.rt": [
        ("let Some(link) = &mut self.link else { return Err(1002); };", "let Some(link) = &self.link else { return Err(1002); };"),
        ("""                    link.probe = true;
                    link.send(frames::TEXT, b"3probe", ctx);
""", """                    link.send(frames::TEXT, b"3probe", ctx);
                    if let Some(link) = &mut self.link { link.probe = true; }
"""),
        ("bytes = bytes.get(n..).unwrap_or_default();", "bytes = &bytes[n.min(bytes.len())..];"),
        ("            let result = match link.reader.read(bytes) {\n", "            let read = link.reader.read(bytes);\n            let result = match read {\n"),
        ("""                    link.held = if control {
                        link.held.saturating_add(n).saturating_sub(message.bytes.len().saturating_add(6))
                    } else { 0 };
""", """                    if let Some(link) = &mut self.link {
                        link.held = if control {
                            link.held.saturating_add(n).saturating_sub(message.bytes.len().saturating_add(6))
                        } else { 0 };
                    }
"""),
        ("                    link.held = link.held.saturating_add(bytes.len());\n",
         "                    if let Some(link) = &mut self.link { link.held = link.held.saturating_add(bytes.len()); }\n"),
    ],
    ONLINE + "live/src/others.rt": [
        ("Some((*it).cast())", "Some(*it as u64)"),
        ("self.rooms.values().any(|room| room.waiting.iter().any(|it| it.own))", "self.rooms.values().any(|room| own(&room.waiting))"),
        ("let is_ours = room.waiting.iter().any(|it| it.own);", "let is_ours = own(&room.waiting);"),
        ("""#[derive(Clone, Default, Drop)]
pub struct Numbers {""", """/// Whether one of these comes from this server itself.
fn own(waiting: &VecDeque<Waiting>) -> bool { false }

#[derive(Clone, Default, Drop)]
pub struct Numbers {"""),
        ("""        if let Some(part) = known.or_else(nearest).and_then(|i| self.parts.get_mut(i)) {
            let changed = part.numbers.distance(&new.numbers) > 0;
            *part = new;
            return changed;
        }
""", """        if let Some(i) = known.or_else(nearest) {
            let changed = self.parts[i].numbers.distance(&new.numbers) > 0;
            self.parts[i] = new;
            return changed;
        }
"""),
    ],
    ONLINE + "parts/office/src/speed.rt": [('const SERVER: &str = "rattle";', 'const SERVER: &str = "blood";')],
    ONLINE + "parts/office/src/merge.rt": [
        # A run has its state to itself. Blood checks that when it compiles.
        ("    state: RefCell<State>,\n", "    state: State,\n"),
        ("Self { id, since, state: RefCell::new(State::default()) }", "Self { id, since, state: State::default() }"),
        ("self.state.try_borrow().map_or(true, |state| state.committed || state.pending.is_some())",
         "self.state.committed || self.state.pending.is_some()"),
        ("""    pub fn run(&self, tx: &mut Tx<'_>, office: &Office) -> Work<Done> {
        let mut state = self.state.try_borrow_mut().map_err(|_| Fault::BadRow)?;
        if let Some(done) = state.recover(tx)?""", """    pub fn run(&mut self, tx: &mut Tx<'_>, office: &Office) -> Work<Done> {
        if let Some(done) = self.state.recover(tx)?"""),
        ("""        let id = &self.id;
        let (receipt, status) = begin(tx, id)?;
        if status.as_deref() != Some("ended") {
            tx.ask(ROLLBACK, &[])?;
            if status.as_deref() == Some("archived") && state.merged > 0 {
                return self.report(tx, office, &mut state, Vec::new());
""", """        let id = &self.id.clone();
        let (receipt, status) = begin(tx, id)?;
        if status.as_deref() != Some("ended") {
            tx.ask(ROLLBACK, &[])?;
            if status.as_deref() == Some("archived") && self.state.merged > 0 {
                return self.report(tx, office, Vec::new());
"""),
        ("return state.commit(tx, receipt, Saved::Reply(partial))?", "return self.state.commit(tx, receipt, Saved::Reply(partial))?"),
        ("        state.commit(tx, receipt, Saved::Board)?;", "        self.state.commit(tx, receipt, Saved::Board)?;"),
        ("if state.failures.iter().any(", "if self.state.failures.iter().any("),
        ("Ok(None) => match state.commit(", "Ok(None) => match self.state.commit("),
        ("            state.commit(tx, receipt, Saved::Failed(from, message))?;", "            self.state.commit(tx, receipt, Saved::Failed(from, message))?;"),
        ("self.report(tx, office, &mut state, errors)", "self.report(tx, office, errors)"),
        ("fn report(&self, tx: &mut Tx<'_>, office: &Office, state: &mut State, mut errors: Vec<Json>) -> Work<Done> {\n        let id = &self.id;",
         "fn report(&mut self, tx: &mut Tx<'_>, office: &Office, mut errors: Vec<Json>) -> Work<Done> {\n        let id = &self.id.clone();"),
        ("for (from, message) in &state.failures {", "for (from, message) in &self.state.failures {"),
        ("let count = state.merged as f64;", "let count = self.state.merged as f64;"),
        ("        state.commit(tx, receipt, Saved::Reply(done))?.ok_or(Fault::BadRow)\n    }\n}", "        self.state.commit(tx, receipt, Saved::Reply(done))?.ok_or(Fault::BadRow)\n    }\n}"),
    ],
    # A list of unknown length doesn't become one of two in Blood.
    ONLINE + "parts/rounds/src/raid_party.rt": [
        ("""pub fn area(room: &Json, theme: u32, callable: &[Json], glancing: f64) -> Work<raid::Room> {
    let mut calls = Vec::new();
    for (i, &code) in CALLED.iter().enumerate() {
        calls.push(match callable.get(i) {
            Some(mob) => own(mob, theme, code)?,
            None => raid::enemy(theme, code).ok_or(Fault::BadRow)?,
        });
    }
""", """fn called(callable: &[Json], theme: u32, i: usize) -> Work<Enemy> {
    let code = CALLED[i];
    match callable.get(i) {
        Some(mob) => own(mob, theme, code),
        None => raid::enemy(theme, code).ok_or(Fault::BadRow),
    }
}

pub fn area(room: &Json, theme: u32, callable: &[Json], glancing: f64) -> Work<raid::Room> {
    let first = called(callable, theme, 0)?;
    let second = called(callable, theme, 1)?;
"""),
        ("calls: calls.try_into().map_err(|_| Fault::BadRow)?", "calls: [first, second]"),
    ],
    ONLINE + "parts/rounds/src/raid.rt": [
        # The room stays in its list, and every use names its place.
        ("""        let room = rooms.get_mut(e.current_room as usize).filter(|r| matches!(r.get("mobs"), Some(Json::List(_))));
""", """        let at = e.current_room as usize;
        let known = rooms.get(at).is_some_and(|r| matches!(r.get("mobs"), Some(Json::List(_))));
"""),
        ("if play == Play::Due && (room.is_none() || theme.is_none()) {", "if play == Play::Due && (!known || theme.is_none()) {"),
        ("""        let Some(room) = room else {
            return Ok(if auto { self.fail(400, "NO_ROOM", "No room to resolve") } else { crate::empty() });
        };
""", """        if !known {
            return Ok(if auto { self.fail(400, "NO_ROOM", "No room to resolve") } else { crate::empty() });
        }
"""),
        ("raid_party::enemies(room, theme)?", "raid_party::enemies(&rooms[at], theme)?"),
        ("raid_party::area(room, theme, &callable, ", "raid_party::area(&rooms[at], theme, &callable, "),
        ("raid_party::update_room(room, theme, &foes, &callable)?", "raid_party::update_room(&mut rooms[at], theme, &foes, &callable)?"),
        # Blood's guards only look. These ask the database or a service.
        ("""            Some(row) if rowbase::text(row, 0)?.as_deref() != Some("in_progress") => Seen::Inactive,
            Some(row) => {
                let number""", """            Some(row) => if rowbase::text(row, 0)?.as_deref() != Some("in_progress") { Seen::Inactive } else {
                let number"""),
        ("""        let current = match seen {
            _ if attempt.order.late().is_some() => false,
""", """        let late = attempt.order.late().is_some();
        let current = if late { false } else { match seen {
"""),
        ("""            _ => return Ok(self.fail(400, "NOT_ACTIVE", "Expedition is not active")),
        };
        if !current {""", """            _ => return Ok(self.fail(400, "NOT_ACTIVE", "Expedition is not active")),
        } };
        if !current {"""),
    ],
    # A function gives a list instead of a walk.
    ONLINE + "parts/rounds/src/shop.rt": [
        ("fn pieces() -> impl Iterator<Item = Piece> {", "fn pieces() -> Vec<Piece> {"),
        ("""        Piece { set, name, slot, price: raids::price(i) }
    }))
""", """        Piece { set, name, slot, price: raids::price(i) }
    })).collect()
"""),
        ("{ pieces().any(|piece|", "{ pieces().iter().any(|piece|"),
        ("let names: Vec<String> = pieces().map(", "let names: Vec<String> = pieces().iter().map("),
        ("let items = pieces().filter_map(", "let items = pieces().iter().filter_map("),
        ("= pieces().find(|piece| piece.id() == id)", "= pieces().into_iter().find(|piece| piece.id() == id)"),
        ("let all: Vec<_> = pieces().map(", "let all: Vec<_> = pieces().iter().map("),
    ],
    ONLINE + "app/src/check.rt": [('println!("game_numbers.value {key:?}");', r'println!("game_numbers.value \"{key}\"");')],
    # The order that somebody changes is taken out of the action and put back. The rest of the action stays readable.
    ONLINE + "parts/office/src/lib.rt": [
        ("""    fn run(&self, tx: &mut Tx<'_>) -> Work<Done> {
        match &self.action {
            Action::Merge(portion) => portion.run(tx, self),
""", """    fn run(&mut self, tx: &mut Tx<'_>) -> Work<Done> {
        if matches!(self.action, Action::Merge(_)) { return self.merge(tx); }
        match &self.action {
            Action::Merge(_) => Err(Fault::BadRow),
"""),
        ("""impl Office {
""", """impl Office {
    fn merge(&mut self, tx: &mut Tx<'_>) -> Work<Done> {
        let Action::Merge(mut portion) = std::mem::replace(&mut self.action, Action::RouletteStats) else { return Err(Fault::BadRow) };
        let done = portion.run(tx, self);
        self.action = Action::Merge(portion);
        done
    }

"""),
    ],
    ONLINE + "parts/rounds/src/lib.rt": [
        ("    fn locks(&self, db: &mut Base, as_of: u64) -> Work<Locks> {", "    fn locks(&mut self, db: &mut Base, as_of: u64) -> Work<Locks> {"),
        ("""        if let Action::Force(attempt) = &self.action {
            attempt.observe(db)?;
            roots.push(Root::Run(attempt.id.clone()));
        }
""", """        if matches!(self.action, Action::Force(_)) { roots.push(Root::Run(self.observe(db)?)); }
"""),
        ("""impl Rounds {
""", """impl Rounds {
    /// Lets an attempt look at its raid. Gives the raid.
    fn observe(&mut self, db: &mut Base) -> Work<String> {
        let Action::Force(mut attempt) = std::mem::replace(&mut self.action, Action::Fill) else {
            return Err(onlineworks::Fault::BadRow);
        };
        let seen = attempt.observe(db);
        let id = attempt.id.clone();
        self.action = Action::Force(attempt);
        seen?;
        Ok(id)
    }

"""),
    ],
    # Two halves of one list can't be changed at the same time.
    "realm/places/src/lib.rt": [
        ("""    let (prefix, suffix) = out.split_at_mut(early);
    let one:""", """    let mut prefix = out[..early].to_vec();
    let mut suffix = out[early..].to_vec();
    let one:"""),
        ("""        first, last, prefix, suffix);
    word
""", """        first, last, &mut prefix, &mut suffix);
    prefix.extend(suffix);
    for i in 0..n { out[i] = prefix[i]; }
    word
"""),
    ],
    # The program for comparisons says this together with its database, because nothing here belongs to the whole program.
    ONLINE + "parts/world/src/lib.rt": [
        ("pub static SINGLY: AtomicBool = AtomicBool::new(false);", "fn singly() -> bool { false }"),
    ],
    ONLINE + "parts/world/src/ambush.rt": [("if SINGLY.load(Ordering::Relaxed) {", "if singly() {")],
    ONLINE + "parts/world/src/cache.rt": [("if SINGLY.load(Ordering::Relaxed) {", "if singly() {")],
    ONLINE + "parts/world/src/site.rt": [
        ("""    let mut roles = vec![0u32; n];
    let (pre, end) = roles.split_at_mut(early);
""", """    let mut roles = vec![0u32; early];
    let mut end = vec![0u32; n - early];
"""),
        ("first, final_room, pre, end);\n", "first, final_room, &mut roles, &mut end);\n    roles.extend(end);\n"),
    ],
    # `tx` may keep what it is asked with, so a piece of something borrowed is copied first.
    ONLINE + "parts/world/src/scenes.rt": [
        ("onlinegrowth::skill_level(tx, player, skill)?", "onlinegrowth::skill_level(tx, player, &skill.clone())?"),
    ],
    ONLINE + "parts/rounds/src/admin.rt": [
        ("""onlineworks::Root::Run(id) => Some(id), _ => None });
    if planned.ne(ids.iter()) {""", """onlineworks::Root::Run(id) => Some(id.clone()), _ => None }).collect::<Vec<String>>();
    if planned != ids {"""),
    ],
    ONLINE + "parts/rounds/src/boss_json.rt": [
        # What a reader gives counts as a part of what it reads, so it is copied.
        ("for &(key, read) in required { result.push((key.to_string(), read(value.get(key)?)?)); }",
         "for &(key, read) in required { let item = read(value.get(key)?)?; result.push((key.to_string(), item.clone())); }"),
        ("if let Some(v) = value.get(key) { result.push((key.to_string(), read(v)?)); }",
         "if let Some(v) = value.get(key) { let item = read(v)?; result.push((key.to_string(), item.clone())); }"),
    ],
    # Guards again.
    ONLINE + "parts/discord/src/links.rt": [
        ("            Action::Claim(_) if settings().secret.is_empty() => Mode::One,\n",
         "            Action::Claim(_) => if settings().secret.is_empty() { Mode::One } else { Mode::Write },\n"),
    ],
    ONLINE + "rows/common/src/write.rt": [
        ("""            "ms" if !in_range(s.parse::<i64>().map_err(|_| Fault::BadRow)?.unsigned_abs()) => return Err(Fault::BadRow),
            "numeric" if !valid_decimal(s) => return Err(Fault::BadRow),
            "double precision" if !s.parse::<f64>().map_err(|_| Fault::BadRow)?.is_finite() => return Err(Fault::BadRow),
""", """            "ms" => if !in_range(s.parse::<i64>().map_err(|_| Fault::BadRow)?.unsigned_abs()) { return Err(Fault::BadRow); },
            "numeric" => if !valid_decimal(s) { return Err(Fault::BadRow); },
            "double precision" => if !s.parse::<f64>().map_err(|_| Fault::BadRow)?.is_finite() { return Err(Fault::BadRow); },
"""),
    ],
    # `ref mut` below an owned value. The translation knows changes in place only behind `&mut`.
    ONLINE + "parts/rounds/src/boss_loot.rt": [
        ("if let Json::Object(ref mut fields) = reward {", "if let Json::Object(fields) = &mut reward {"),
    ],
    ONLINE + "shared/events/src/templates.rt": [
        ("if let Json::Object(ref mut fields) = obj {", "if let Json::Object(fields) = &mut obj {"),
    ],
    ONLINE + "shared/settle/src/lib.rt": [
        # The names lie in the same item as the book that is changed.
        ("    for (book, members) in &mut books {\n", "    for i in 0..books.len() {\n        let (book, members) = &mut books[i];\n"),
        ("if *amount > 0 { book.count(kind, *amount)?; }", "if *amount > 0 { let kind = kind.to_string(); book.count(&kind, *amount)?; }"),
    ],
    ONLINE + "shared/fighters/src/template.rt": [
        # Each worker looks for the tables until it has found them.
        ('''/// Whether the two tables are there and this server may use them. That stays so once it is.
''', '''fn knows_parts(tx: &Tx<'_>) -> bool { false }
fn learn_parts(tx: &mut Tx<'_>, found: bool) {}

/// Whether the two tables are there and this server may use them. That stays so once it is.
'''),
        ("    static THERE: AtomicBool = AtomicBool::new(false);\n", ""),
        ("if !THERE.load(Ordering::Relaxed) {", "if !knows_parts(tx) {"),
        ("THERE.store(!found.is_empty(), Ordering::Relaxed);", "learn_parts(tx, !found.is_empty());"),
        ("Ok(THERE.load(Ordering::Relaxed))", "Ok(knows_parts(tx))"),
    ],
    ONLINE + "shared/growth/src/lib.rt": [
        ("Some(Json::Number(n)) if *n > u32::MAX as f64 => Err(Fault::BadRow),", "Some(Json::Number(n)) if *n > 4_294_967_295.0 => Err(Fault::BadRow),"),
        ("""        Json::Object(fields) if fields.iter().all(|(_, v)| matches!(v, Json::Number(_))) => fields,
""", """        Json::Object(fields) => if fields.iter().all(|(_, v)| matches!(v, Json::Number(_))) { fields } else { Vec::new() },
"""),
    ],
    # This trial counts its questions. Its connection is that of an action here, and a layer counts.
    ONLINE + "rows/trials/src/main.rt": [
        ("""struct Trial { base: Base, now: u64, writes: usize }

impl Session for Trial {
    fn now(&self) -> u64 { self.now }
    fn ask(&mut self, sql: &str, args: &[&dyn ToParam]) -> Work<Rows> {
        self.writes = self.writes.saturating_add(1);
        Ok(self.base.ask(sql, args)?)
    }
}
""", """use onlineworks::Tx as Trial;

fn asked(_: &Trial) -> usize { 0 }
"""),
        ("db.writes", "asked(db)", 8),
    ],
    ONLINE + "works/trials/src/main.rt": [
        ('tx.one(ADD, &[&if self.name == "packet-hidden" { -5 } else { -4 }, &1])?;',
         'let rest: i32 = if self.name == "packet-hidden" { -5 } else { -4 };\n        tx.one(ADD, &[&rest, &1])?;'),
    ],
    ONLINE + "works/trials/src/random.rt": [
        ('format!("{:?}{:?}", row.get_i32(0).unwrap(), row.get_i32(1).unwrap())', 'format!("{}={}", row.get_i32(0).unwrap().unwrap(), row.get_i32(1).unwrap().unwrap())'),
    ],
    # Blood doesn't walk through a list while something still looks at an item of it.
    "made/realm_online_shared_hand_pvp/src/fight_tests.rt": [("for e in &shots {", "for e in &own(&f, false) {")],
}


def edited(file, text):
    """The text of a file with our changes."""
    name = file.replace("\\", "/").split("/public/")[-1]
    if "/made/" in name:
        name = "made/" + name.split("/made/")[1]
    for old, new, *times in EDITS.get(name, ()):
        if text.count(old) != (times or [1])[0]:
            raise ValueError(f"{name} has this {text.count(old)} times: {old[:80]!r}")
        text = text.replace(old, new)
    return text
