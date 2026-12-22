//! Dependency-free CIWG benchmark fixture.
use std::collections::HashMap;
use std::hint::black_box;
use std::time::Duration;

pub const NONE: u32 = u32::MAX;
#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash)]
pub struct Handle {
    pub document: u64,
    pub slot: u32,
    pub generation: u32,
}
#[derive(Clone, Debug)]
pub struct CorpusNode {
    pub name: String,
    pub text: String,
    pub parent: Option<usize>,
}
#[derive(Clone, Copy)]
struct Slot {
    generation: u32,
    row: u32,
    live: bool,
}
#[derive(Default, Clone)]
pub struct Interns {
    values: Vec<String>,
    ids: HashMap<String, u32>,
}
impl Interns {
    pub fn intern(&mut self, s: &str) -> u32 {
        if let Some(&x) = self.ids.get(s) {
            return x;
        }
        let x = self.values.len() as u32;
        self.values.push(s.to_owned());
        self.ids.insert(s.to_owned(), x);
        x
    }
    pub fn get(&self, x: u32) -> &str {
        &self.values[x as usize]
    }
    pub fn len(&self) -> usize {
        self.values.len()
    }
    pub fn is_empty(&self) -> bool {
        self.values.is_empty()
    }
    pub fn map_capacity(&self) -> usize {
        self.ids.capacity()
    }
}
fn check(a: &[Slot], h: Handle, d: u64) -> Result<usize, &'static str> {
    if h.document != d {
        return Err("wrong document");
    }
    let s = a.get(h.slot as usize).ok_or("unknown slot")?;
    if !s.live || s.generation != h.generation {
        return Err("stale handle");
    }
    Ok(s.row as usize)
}
fn alloc(a: &mut Vec<Slot>, f: &mut Vec<u32>, row: u32, d: u64) -> Handle {
    if let Some(i) = f.pop() {
        let s = &mut a[i as usize];
        s.live = true;
        s.row = row;
        return Handle {
            document: d,
            slot: i,
            generation: s.generation,
        };
    }
    let i = a.len() as u32;
    a.push(Slot {
        generation: 1,
        row,
        live: true,
    });
    Handle {
        document: d,
        slot: i,
        generation: 1,
    }
}
fn retire(a: &mut [Slot], f: &mut Vec<u32>, i: u32) {
    let s = &mut a[i as usize];
    s.live = false;
    if let Some(next) = s.generation.checked_add(1) {
        s.generation = next;
        f.push(i)
    }
}
#[derive(Clone)]
struct Owned {
    name: String,
    text: String,
    parent: Option<Handle>,
    children: Vec<Handle>,
}
#[derive(Clone, Copy)]
struct Link {
    parent: u32,
    first: u32,
    next: u32,
}
#[derive(Clone, Copy)]
struct Interned {
    name: u32,
    text: u32,
    link: Link,
}
pub struct NaiveAos {
    document: u64,
    nodes: Vec<Owned>,
    slots: Vec<Slot>,
    free: Vec<u32>,
    pub root: Handle,
}
pub struct SharedAos {
    document: u64,
    nodes: Vec<Interned>,
    slots: Vec<Slot>,
    free: Vec<u32>,
    pub interns: Interns,
    pub root: Handle,
}
pub struct Soa {
    document: u64,
    names: Vec<u32>,
    texts: Vec<u32>,
    parents: Vec<u32>,
    first: Vec<u32>,
    next: Vec<u32>,
    slots: Vec<Slot>,
    free: Vec<u32>,
    pub interns: Interns,
    pub root: Handle,
    overlay: Vec<(u32, u32)>,
}
pub fn corpus(shape: &str, n: usize) -> Vec<CorpusNode> {
    let n = n.max(1);
    (0..n)
        .map(|i| {
            let unique = shape == "unique";
            CorpusNode {
                name: if unique {
                    format!("document-node-{i:08}")
                } else {
                    format!("section-{}", i % 16)
                },
                text: if unique {
                    format!("unique paragraph {i} records field observations.")
                } else {
                    format!("repeated paragraph {} with stable vocabulary.", i % 8)
                },
                parent: if i == 0 {
                    None
                } else if shape == "deep" {
                    Some(i - 1)
                } else {
                    Some((i - 1) / 4)
                },
            }
        })
        .collect()
}
impl NaiveAos {
    pub fn try_from_corpus(c: &[CorpusNode]) -> Result<Self, &'static str> {
        if c.is_empty() {
            Err("empty corpus")
        } else {
            Ok(Self::from_corpus(c))
        }
    }
    pub fn from_corpus(c: &[CorpusNode]) -> Self {
        let mut d = Self {
            document: 1,
            nodes: Vec::with_capacity(c.len()),
            slots: Vec::new(),
            free: Vec::new(),
            root: Handle {
                document: 1,
                slot: 0,
                generation: 0,
            },
        };
        let mut hs = Vec::with_capacity(c.len());
        for n in c {
            let h = alloc(&mut d.slots, &mut d.free, d.nodes.len() as u32, 1);
            hs.push(h);
            d.nodes.push(Owned {
                name: n.name.clone(),
                text: n.text.clone(),
                parent: None,
                children: Vec::new(),
            })
        }
        for (i, n) in c.iter().enumerate() {
            if let Some(p) = n.parent {
                d.nodes[i].parent = Some(hs[p]);
                d.nodes[p].children.push(hs[i])
            }
        }
        d.root = hs[0];
        d
    }
    pub fn traverse(&self) -> usize {
        let mut s = vec![self.root];
        let mut n = 0;
        while let Some(h) = s.pop() {
            if let Ok(r) = check(&self.slots, h, self.document) {
                n += 1;
                s.extend(self.nodes[r].children.iter().rev().copied())
            }
        }
        n
    }
    pub fn digest(&self) -> u64 {
        let mut h = 1469598103934665603;
        fn m(h: &mut u64, b: u8) {
            *h = (*h ^ b as u64).wrapping_mul(1099511628211)
        }
        let mut stack = vec![(self.root, false)];
        while let Some((x, exit)) = stack.pop() {
            if let Ok(r) = check(&self.slots, x, self.document) {
                if exit {
                    m(&mut h, 2);
                    continue;
                }
                for b in self.nodes[r]
                    .name
                    .bytes()
                    .chain([0])
                    .chain(self.nodes[r].text.bytes())
                    .chain([0])
                {
                    m(&mut h, b);
                }
                m(&mut h, 1);
                stack.push((x, true));
                for &c in self.nodes[r].children.iter().rev() {
                    stack.push((c, false));
                }
            }
        }
        h
    }
    pub fn rename(&mut self, h: Handle, s: &str) -> Result<(), &'static str> {
        let r = check(&self.slots, h, self.document)?;
        self.nodes[r].name = s.to_owned();
        Ok(())
    }
    pub fn delete_leaf(&mut self, h: Handle) -> Result<(), &'static str> {
        let r = check(&self.slots, h, self.document)?;
        if h == self.root {
            return Err("cannot delete root");
        }
        if !self.nodes[r].children.is_empty() {
            return Err("not a leaf");
        }
        if let Some(parent) = self.nodes[r].parent {
            let p = check(&self.slots, parent, self.document)?;
            self.nodes[p].children.retain(|child| *child != h);
        }
        retire(&mut self.slots, &mut self.free, h.slot);
        Ok(())
    }
}
fn make_interned(c: &[CorpusNode]) -> (Vec<Interned>, Vec<Slot>, Vec<u32>, Interns, Handle) {
    let mut n = Vec::with_capacity(c.len());
    let mut s = Vec::new();
    let mut f = Vec::new();
    let mut d = Interns::default();
    let mut hs = Vec::with_capacity(c.len());
    for x in c {
        hs.push(alloc(&mut s, &mut f, n.len() as u32, 1));
        n.push(Interned {
            name: d.intern(&x.name),
            text: d.intern(&x.text),
            link: Link {
                parent: NONE,
                first: NONE,
                next: NONE,
            },
        })
    }
    let mut last_child = vec![NONE; c.len()];
    for (i, x) in c.iter().enumerate() {
        if let Some(p) = x.parent {
            n[i].link.parent = hs[p].slot;
            if last_child[p] == NONE {
                n[p].link.first = hs[i].slot;
            } else {
                n[last_child[p] as usize].link.next = hs[i].slot;
            }
            last_child[p] = hs[i].slot;
        }
    }
    (n, s, f, d, hs[0])
}
fn row_for(s: &[Slot], logical: u32) -> Option<usize> {
    s.get(logical as usize)
        .filter(|x| x.live)
        .map(|x| x.row as usize)
}
fn walk_links(n: &[Interned], s: &[Slot], r: Handle) -> usize {
    let mut st = vec![r.slot];
    let mut k = 0;
    while let Some(x) = st.pop() {
        let Some(row) = row_for(s, x) else { continue };
        k += 1;
        let mut c = n[row].link.first;
        while c != NONE {
            st.push(c);
            let Some(child_row) = row_for(s, c) else {
                break;
            };
            c = n[child_row].link.next
        }
    }
    k
}
fn digest_interned(n: &[Interned], s: &[Slot], d: &Interns, r: Handle) -> u64 {
    let mut h = 1469598103934665603;
    fn m(h: &mut u64, b: u8) {
        *h = (*h ^ b as u64).wrapping_mul(1099511628211)
    }
    let mut stack = vec![(r.slot, false)];
    while let Some((x, exit)) = stack.pop() {
        let Some(row) = row_for(s, x) else { continue };
        if exit {
            m(&mut h, 2);
            continue;
        }
        let z = &n[row];
        for b in d
            .get(z.name)
            .bytes()
            .chain([0])
            .chain(d.get(z.text).bytes())
            .chain([0])
        {
            m(&mut h, b);
        }
        m(&mut h, 1);
        stack.push((x, true));
        let mut children = Vec::new();
        let mut c = z.link.first;
        while c != NONE {
            children.push(c);
            let Some(child_row) = row_for(s, c) else {
                break;
            };
            c = n[child_row].link.next;
        }
        for c in children.into_iter().rev() {
            stack.push((c, false));
        }
    }
    h
}
impl SharedAos {
    pub fn try_from_corpus(c: &[CorpusNode]) -> Result<Self, &'static str> {
        if c.is_empty() {
            Err("empty corpus")
        } else {
            Ok(Self::from_corpus(c))
        }
    }
    pub fn dictionary_len(&self) -> usize {
        self.interns.len()
    }
    pub fn free_slots(&self) -> usize {
        self.free.len()
    }
    pub fn from_corpus(c: &[CorpusNode]) -> Self {
        let (n, s, f, d, r) = make_interned(c);
        Self {
            document: 1,
            nodes: n,
            slots: s,
            free: f,
            interns: d,
            root: r,
        }
    }
    pub fn traverse(&self) -> usize {
        walk_links(&self.nodes, &self.slots, self.root)
    }
    pub fn digest(&self) -> u64 {
        digest_interned(&self.nodes, &self.slots, &self.interns, self.root)
    }
    pub fn rename(&mut self, h: Handle, s: &str) -> Result<(), &'static str> {
        let r = check(&self.slots, h, self.document)?;
        self.nodes[r].name = self.interns.intern(s);
        Ok(())
    }
    pub fn delete_leaf(&mut self, h: Handle) -> Result<(), &'static str> {
        let row = check(&self.slots, h, self.document)?;
        if h == self.root {
            return Err("cannot delete root");
        }
        if self.nodes[row].link.first != NONE {
            return Err("not a leaf");
        }
        let parent = self.nodes[row].link.parent;
        let prow = row_for(&self.slots, parent).ok_or("invalid parent")?;
        let mut cur = self.nodes[prow].link.first;
        let mut prev = NONE;
        while cur != NONE && cur != h.slot {
            prev = cur;
            let cr = row_for(&self.slots, cur).ok_or("invalid sibling")?;
            cur = self.nodes[cr].link.next;
        }
        if cur != h.slot {
            return Err("not a child");
        }
        let next = self.nodes[row].link.next;
        if prev == NONE {
            self.nodes[prow].link.first = next;
        } else {
            let pr = row_for(&self.slots, prev).ok_or("invalid sibling")?;
            self.nodes[pr].link.next = next;
        }
        retire(&mut self.slots, &mut self.free, h.slot);
        Ok(())
    }
}
impl Soa {
    pub fn try_from_corpus(c: &[CorpusNode]) -> Result<Self, &'static str> {
        if c.is_empty() {
            Err("empty corpus")
        } else {
            Ok(Self::from_corpus(c))
        }
    }
    pub fn dictionary_len(&self) -> usize {
        self.interns.len()
    }
    pub fn free_slots(&self) -> usize {
        self.free.len()
    }
    pub fn from_corpus(c: &[CorpusNode]) -> Self {
        let (n, s, f, d, r) = make_interned(c);
        let mut x = Self {
            document: 1,
            names: Vec::with_capacity(n.len()),
            texts: Vec::with_capacity(n.len()),
            parents: Vec::with_capacity(n.len()),
            first: Vec::with_capacity(n.len()),
            next: Vec::with_capacity(n.len()),
            slots: s,
            free: f,
            interns: d,
            root: r,
            overlay: Vec::new(),
        };
        for z in n {
            x.names.push(z.name);
            x.texts.push(z.text);
            x.parents.push(z.link.parent);
            x.first.push(z.link.first);
            x.next.push(z.link.next)
        }
        x
    }
    pub fn traverse(&self) -> usize {
        let mut st = vec![self.root.slot];
        let mut k = 0;
        while let Some(x) = st.pop() {
            let Some(row) = row_for(&self.slots, x) else {
                continue;
            };
            k += 1;
            let mut c = self.first[row];
            while c != NONE {
                st.push(c);
                let Some(child_row) = row_for(&self.slots, c) else {
                    break;
                };
                c = self.next[child_row]
            }
        }
        k
    }
    pub fn digest(&self) -> u64 {
        let mut h = 1469598103934665603;
        fn m(h: &mut u64, b: u8) {
            *h = (*h ^ b as u64).wrapping_mul(1099511628211)
        }
        let mut stack = vec![(self.root.slot, false)];
        while let Some((r, exit)) = stack.pop() {
            let Some(i) = row_for(&self.slots, r) else {
                continue;
            };
            if exit {
                m(&mut h, 2);
                continue;
            }
            let name = self
                .overlay
                .iter()
                .rev()
                .find(|(row, _)| *row == r)
                .map(|(_, id)| *id)
                .unwrap_or(self.names[i]);
            for b in self
                .interns
                .get(name)
                .bytes()
                .chain([0])
                .chain(self.interns.get(self.texts[i]).bytes())
                .chain([0])
            {
                m(&mut h, b);
            }
            m(&mut h, 1);
            stack.push((r, true));
            let mut children = Vec::new();
            let mut c = self.first[i];
            while c != NONE {
                children.push(c);
                let Some(child_row) = row_for(&self.slots, c) else {
                    break;
                };
                c = self.next[child_row];
            }
            for c in children.into_iter().rev() {
                stack.push((c, false));
            }
        }
        h
    }
    pub fn rename(&mut self, h: Handle, s: &str) -> Result<(), &'static str> {
        check(&self.slots, h, self.document)?;
        let id = self.interns.intern(s);
        if let Some((_, value)) = self.overlay.iter_mut().find(|(slot, _)| *slot == h.slot) {
            *value = id;
        } else {
            self.overlay.push((h.slot, id));
        }
        Ok(())
    }
    pub fn delete_leaf(&mut self, h: Handle) -> Result<(), &'static str> {
        let row = check(&self.slots, h, self.document)?;
        if h == self.root {
            return Err("cannot delete root");
        }
        if self.first[row] != NONE {
            return Err("not a leaf");
        }
        let parent = self.parents[row];
        let prow = row_for(&self.slots, parent).ok_or("invalid parent")?;
        let mut cur = self.first[prow];
        let mut prev = NONE;
        while cur != NONE && cur != h.slot {
            prev = cur;
            let cr = row_for(&self.slots, cur).ok_or("invalid sibling")?;
            cur = self.next[cr];
        }
        if cur != h.slot {
            return Err("not a child");
        }
        let next = self.next[row];
        if prev == NONE {
            self.first[prow] = next;
        } else {
            let pr = row_for(&self.slots, prev).ok_or("invalid sibling")?;
            self.next[pr] = next;
        }
        self.overlay.retain(|(slot, _)| *slot != h.slot);
        retire(&mut self.slots, &mut self.free, h.slot);
        Ok(())
    }
    pub fn overlay_len(&self) -> usize {
        self.overlay.len()
    }
}
pub fn percentile(mut x: Vec<Duration>, p: f64) -> u128 {
    if x.is_empty() {
        0
    } else {
        x.sort_unstable();
        x[((x.len() - 1) as f64 * p).round() as usize].as_nanos()
    }
}
pub fn black_box_digest<T: Copy>(x: T) -> T {
    black_box(x)
}
fn compact_rows(nodes: &mut Vec<Interned>, slots: &mut [Slot]) {
    let mut live = vec![false; nodes.len()];
    for s in slots.iter().filter(|s| s.live) {
        live[s.row as usize] = true;
    }
    let order: Vec<usize> = (0..nodes.len()).rev().filter(|r| live[*r]).collect();
    let mut remap = vec![NONE; nodes.len()];
    for (n, &o) in order.iter().enumerate() {
        remap[o] = n as u32;
    }
    let old = nodes.clone();
    *nodes = order.iter().map(|&r| old[r]).collect();
    for s in slots.iter_mut().filter(|s| s.live) {
        s.row = remap[s.row as usize]
    }
}
impl NaiveAos {
    pub fn compact(&mut self) {
        let mut live = vec![false; self.nodes.len()];
        for s in self.slots.iter().filter(|s| s.live) {
            live[s.row as usize] = true;
        }
        let order: Vec<usize> = (0..self.nodes.len()).rev().filter(|r| live[*r]).collect();
        let mut remap = vec![0; self.nodes.len()];
        for (n, &o) in order.iter().enumerate() {
            remap[o] = n;
        }
        let old = self.nodes.clone();
        self.nodes = order.iter().map(|&r| old[r].clone()).collect();
        for s in self.slots.iter_mut().filter(|s| s.live) {
            s.row = remap[s.row as usize] as u32
        }
    }
}
impl SharedAos {
    pub fn compact(&mut self) {
        compact_rows(&mut self.nodes, &mut self.slots)
    }
}
impl Soa {
    pub fn compact(&mut self) {
        for &(slot, name) in &self.overlay {
            if let Some(row) = row_for(&self.slots, slot) {
                self.names[row] = name;
            }
        }
        self.overlay.clear();
        let mut n: Vec<_> = (0..self.names.len())
            .map(|i| Interned {
                name: self.names[i],
                text: self.texts[i],
                link: Link {
                    parent: self.parents[i],
                    first: self.first[i],
                    next: self.next[i],
                },
            })
            .collect();
        compact_rows(&mut n, &mut self.slots);
        self.names = n.iter().map(|x| x.name).collect();
        self.texts = n.iter().map(|x| x.text).collect();
        self.parents = n.iter().map(|x| x.link.parent).collect();
        self.first = n.iter().map(|x| x.link.first).collect();
        self.next = n.iter().map(|x| x.link.next).collect()
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn connected() {
        let c = corpus("repeated", 32);
        assert_eq!(NaiveAos::from_corpus(&c).traverse(), 32);
        assert_eq!(SharedAos::from_corpus(&c).traverse(), 32);
        assert_eq!(Soa::from_corpus(&c).traverse(), 32)
    }
    #[test]
    fn stale_reuse() {
        let c = corpus("deep", 3);
        let mut a = NaiveAos::from_corpus(&c);
        let h = Handle {
            document: 1,
            slot: 2,
            generation: 1,
        };
        a.delete_leaf(h).unwrap();
        assert!(a.rename(h, "stale").is_err());
        let fresh = alloc(&mut a.slots, &mut a.free, 2, 1);
        assert_ne!(fresh.generation, h.generation)
    }
    #[test]
    fn wrong_document() {
        let c = corpus("repeated", 2);
        let mut a = NaiveAos::from_corpus(&c);
        assert!(
            a.rename(
                Handle {
                    document: 2,
                    slot: 0,
                    generation: 1
                },
                "x"
            )
            .is_err()
        )
    }
    #[test]
    fn digest_survives_compaction() {
        let c = corpus("repeated", 24);
        let mut a = SharedAos::from_corpus(&c);
        let before = a.digest();
        a.compact();
        assert_eq!(a.traverse(), 24);
        assert_eq!(a.digest(), before);
    }
    #[test]
    fn soa_overlay_resolves_and_commits() {
        let c = corpus("repeated", 8);
        let mut a = Soa::from_corpus(&c);
        let before = a.digest();
        a.rename(a.root, "hot-overlay").unwrap();
        assert_eq!(a.overlay_len(), 1);
        assert_ne!(a.digest(), before);
        a.compact();
        assert_eq!(a.overlay_len(), 0);
        assert_eq!(a.traverse(), 8);
    }
    #[test]
    fn empty_and_deep_inputs() {
        assert!(NaiveAos::try_from_corpus(&[]).is_err());
        let c = corpus("deep", 10_000);
        assert_eq!(Soa::from_corpus(&c).traverse(), 10_000);
    }
    #[test]
    fn generation_overflow_retire_is_permanent() {
        let c = corpus("repeated", 1);
        let mut a = NaiveAos::from_corpus(&c);
        a.slots[0].generation = u32::MAX;
        retire(&mut a.slots, &mut a.free, 0);
        assert!(a.free.is_empty());
        assert!(a.rename(a.root, "stale").is_err());
    }
    #[test]
    fn all_backends_keep_ordered_digest_and_handles() {
        let c = corpus("repeated", 40);
        let mut owned = NaiveAos::from_corpus(&c);
        let mut aos = SharedAos::from_corpus(&c);
        let mut soa = Soa::from_corpus(&c);
        let child = Handle {
            document: 1,
            slot: 7,
            generation: 1,
        };
        assert_eq!(owned.digest(), aos.digest());
        assert_eq!(aos.digest(), soa.digest());
        owned.compact();
        aos.compact();
        soa.compact();
        assert_eq!(owned.digest(), aos.digest());
        assert_eq!(aos.digest(), soa.digest());
        owned.rename(child, "changed").unwrap();
        aos.rename(child, "changed").unwrap();
        soa.rename(child, "changed").unwrap();
        assert_eq!(owned.digest(), aos.digest());
        assert_eq!(aos.digest(), soa.digest());
        owned.compact();
        aos.compact();
        soa.compact();
        owned.rename(child, "changed-again").unwrap();
        aos.rename(child, "changed-again").unwrap();
        soa.rename(child, "changed-again").unwrap();
        assert_eq!(owned.digest(), aos.digest());
        assert_eq!(aos.digest(), soa.digest());
    }
    #[test]
    fn common_leaf_deletion_matches() {
        let c = corpus("repeated", 12);
        let h = Handle {
            document: 1,
            slot: 11,
            generation: 1,
        };
        let mut a = NaiveAos::from_corpus(&c);
        let mut b = SharedAos::from_corpus(&c);
        let mut d = Soa::from_corpus(&c);
        a.delete_leaf(h).unwrap();
        b.delete_leaf(h).unwrap();
        d.delete_leaf(h).unwrap();
        assert_eq!(a.traverse(), 11);
        assert_eq!(b.traverse(), 11);
        assert_eq!(d.traverse(), 11);
        assert_eq!(a.digest(), b.digest());
        assert_eq!(b.digest(), d.digest());
        a.compact();
        b.compact();
        d.compact();
        assert_eq!(a.digest(), b.digest());
        assert_eq!(b.digest(), d.digest());
    }
}
