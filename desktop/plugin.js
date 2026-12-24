/**
 * Hermes Artifacts — Desktop page for the self-hosted artifactd service.
 *
 * Route: /hermes-artifacts (sidebar "Artifacts" + command palette; /artifacts is the app's built-in Library).
 * Backend: dashboard/plugin_api.py mounted at /api/plugins/hermes-artifacts/.
 */
import {
  cn, host,
  ROUTES_AREA, SIDEBAR_NAV_AREA, PALETTE_AREA,
  Button, Badge,
} from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { useState, useEffect, useCallback } from 'react'

const ID = 'hermes-artifacts'
const PAGE = '/hermes-artifacts'

async function api(ctx, method, path, body) {
  const opts = { method, timeoutMs: 30000 }
  if (body !== undefined) opts.body = body
  return ctx.rest(path, opts)
}

function errText(e) {
  if (!e) return 'Unknown error'
  if (typeof e === 'string') return e
  if (e.message) return e.message
  return String(e)
}

function fmtTime(ts) {
  if (!ts) return '—'
  try { return new Date(ts).toLocaleString() } catch { return String(ts) }
}

function fmtBytes(n) {
  if (n == null) return '—'
  if (n < 1024) return n + ' B'
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB'
  return (n / (1024 * 1024)).toFixed(1) + ' MB'
}

function openUrl(ctx, url) {
  try {
    if (ctx && ctx.os && typeof ctx.os.openExternal === 'function') { ctx.os.openExternal(url); return }
  } catch {}
  try { window.open(url, '_blank', 'noopener,noreferrer') } catch {}
}

async function copyText(ctx, text) {
  try {
    if (ctx && ctx.os && typeof ctx.os.writeClipboard === 'function') {
      const ok = await ctx.os.writeClipboard(text)
      if (ok) return true
    }
  } catch {}
  try { await navigator.clipboard.writeText(text); return true } catch { return false }
}

// ── small UI atoms ──────────────────────────────────────────────────────

function Btn({ children, onClick, disabled, primary, danger, title, className }) {
  return jsx('button', {
    type: 'button', title, disabled, onClick,
    className: cn(
      'px-2.5 py-1 text-xs rounded-md border transition-colors disabled:opacity-50 disabled:cursor-not-allowed',
      primary ? 'border-transparent bg-primary text-primary-foreground hover:opacity-90' : 'border-border hover:bg-muted/60',
      danger ? 'text-red-400 border-red-400/40' : '',
      className
    ),
    children,
  })
}

function Field({ label, children }) {
  return jsxs('label', {
    className: 'flex flex-col gap-1 text-xs',
    children: [
      jsx('span', { className: 'text-muted-foreground', children: label }),
      children,
    ],
  })
}

const inputCls = 'w-full rounded-md border border-border bg-transparent px-2 py-1 text-xs text-foreground outline-none focus:border-primary'

function Tab({ active, onClick, children, count }) {
  return jsxs('button', {
    type: 'button', onClick,
    className: cn('px-3 py-1.5 text-xs rounded-md border-b-2 -mb-px transition-colors',
      active ? 'border-primary text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground'),
    children: [children, count != null ? jsx('span', { className: 'ml-1 opacity-60', children: '(' + count + ')' }) : null],
  })
}

function Banner({ kind, children, onClose }) {
  if (!children) return null
  const cls = kind === 'error' ? 'border-red-400/50 text-red-300 bg-red-500/10'
    : kind === 'ok' ? 'border-green-400/50 text-green-300 bg-green-500/10'
    : 'border-border text-muted-foreground bg-muted/30'
  return jsxs('div', {
    className: cn('flex items-start justify-between gap-2 rounded-md border px-3 py-2 text-xs', cls),
    children: [jsx('div', { className: 'min-w-0 break-words', children }), onClose ? jsx('button', { type: 'button', onClick: onClose, className: 'opacity-60 hover:opacity-100', children: '×' }) : null],
  })
}

// ── Create form (publish new artifact) ──────────────────────────────────

function CreateForm({ ctx, onCreated, onCancel }) {
  const [title, setTitle] = useState('')
  const [slug, setSlug] = useState('')
  const [path, setPath] = useState('')
  const [description, setDescription] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const pick = async () => {
    try {
      if (ctx.os && typeof ctx.os.pickOpenPath === 'function') {
        const p = await ctx.os.pickOpenPath({ filters: [{ name: 'HTML', extensions: ['html', 'htm'] }] })
        if (p) setPath(p)
      }
    } catch {}
  }

  const submit = async () => {
    setError(''); setBusy(true)
    try {
      const body = { title: title || 'Untitled artifact', path }
      if (slug) body.slug = slug
      if (description) body.description = description
      const art = await api(ctx, 'POST', '/artifacts', body)
      onCreated(art)
    } catch (e) { setError(errText(e)) } finally { setBusy(false) }
  }

  return jsxs('div', {
    className: 'rounded-lg border border-border p-4 flex flex-col gap-3 max-w-xl',
    children: [
      jsx('div', { className: 'text-sm font-medium', children: 'Publish a new artifact' }),
      jsx('div', { className: 'text-xs text-muted-foreground', children: 'Provide an HTML file on the Hermes server, or use the file picker when the Desktop runs on the same machine. The artifact stays owner-only until you create a share link.' }),
      jsxs('div', { className: 'grid grid-cols-2 gap-3', children: [
        jsx(Field, { label: 'Title', children: jsx('input', { className: inputCls, value: title, onChange: e => setTitle(e.target.value), placeholder: 'Home server snapshot' }) }),
        jsx(Field, { label: 'Slug (optional)', children: jsx('input', { className: inputCls, value: slug, onChange: e => setSlug(e.target.value), placeholder: 'server-snapshot' }) }),
      ] }),
      jsx(Field, { label: 'HTML file path (on the Hermes server)', children: jsxs('div', { className: 'flex gap-2', children: [
        jsx('input', { className: inputCls, value: path, onChange: e => setPath(e.target.value), placeholder: '/opt/data/.../page.html' }),
        jsx(Btn, { onClick: pick, children: 'Pick…' }),
      ] }) }),
      jsx(Field, { label: 'Description (optional)', children: jsx('input', { className: inputCls, value: description, onChange: e => setDescription(e.target.value) }) }),
      jsx(Banner, { kind: 'error', children: error }),
      jsxs('div', { className: 'flex gap-2', children: [
        jsx(Btn, { primary: true, disabled: busy || !path.trim(), onClick: submit, children: busy ? 'Publishing…' : 'Publish' }),
        jsx(Btn, { onClick: onCancel, disabled: busy, children: 'Cancel' }),
      ] }),
    ],
  })
}

// ── Overview tab ────────────────────────────────────────────────────────

function OverviewTab({ ctx, art, reload, onDelete }) {
  const [path, setPath] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  const [error, setError] = useState('')
  const [editing, setEditing] = useState(false)
  const [form, setForm] = useState({ title: art.title, description: art.description || '', slug: art.slug })
  const [confirmDelete, setConfirmDelete] = useState(false)

  useEffect(() => { setForm({ title: art.title, description: art.description || '', slug: art.slug }) }, [art.id, art.title, art.description, art.slug])

  const openPreview = async () => {
    setError('')
    try {
      const tok = await api(ctx, 'POST', `/artifacts/${encodeURIComponent(art.id)}/preview-token`)
      openUrl(ctx, tok.url)
    } catch (e) { setError(errText(e)) }
  }

  const publish = async () => {
    setBusy(true); setError(''); setMsg('')
    try {
      const res = await api(ctx, 'POST', `/artifacts/${encodeURIComponent(art.id)}/versions`, { path, note: note || undefined })
      setMsg(`Published version ${res.version}.`)
      setPath(''); setNote('')
      await reload()
    } catch (e) { setError(errText(e)) } finally { setBusy(false) }
  }

  const saveMeta = async () => {
    setBusy(true); setError(''); setMsg('')
    try {
      await api(ctx, 'PATCH', `/artifacts/${encodeURIComponent(art.id)}`, form)
      setEditing(false); setMsg('Saved.')
      await reload()
    } catch (e) { setError(errText(e)) } finally { setBusy(false) }
  }

  const toggleStatus = async () => {
    setBusy(true); setError('')
    try {
      await api(ctx, 'PATCH', `/artifacts/${encodeURIComponent(art.id)}`, { status: art.status === 'published' ? 'unpublished' : 'published' })
      await reload()
    } catch (e) { setError(errText(e)) } finally { setBusy(false) }
  }

  const doDelete = async () => {
    setBusy(true); setError('')
    try { await api(ctx, 'DELETE', `/artifacts/${encodeURIComponent(art.id)}`); onDelete() }
    catch (e) { setError(errText(e)); setBusy(false) }
  }

  return jsxs('div', { className: 'flex flex-col gap-4', children: [
    jsxs('div', { className: 'rounded-lg border border-border p-4 flex flex-col gap-3', children: [
      jsxs('div', { className: 'flex items-center gap-2 flex-wrap', children: [
        jsx('div', { className: 'text-sm font-medium', children: art.title }),
        jsx(Badge, { children: art.status }),
        jsx(Badge, { children: 'v' + art.current_version }),
      ] }),
      jsxs('div', { className: 'flex items-center gap-2 text-xs text-muted-foreground', children: [
        jsx('code', { className: 'text-foreground', children: art.url }),
        jsx(Btn, { onClick: () => copyText(ctx, art.url).then(ok => setMsg(ok ? 'URL copied.' : 'Copy failed.')) , children: 'Copy URL' }),
      ] }),
      art.description ? jsx('div', { className: 'text-xs text-muted-foreground', children: art.description }) : null,
      jsxs('div', { className: 'flex gap-2 flex-wrap', children: [
        jsx(Btn, { primary: true, onClick: openPreview, children: 'Open in browser (owner preview)' }),
        jsx(Btn, { onClick: () => setEditing(v => !v), children: editing ? 'Close editor' : 'Edit metadata' }),
        jsx(Btn, { onClick: toggleStatus, disabled: busy, children: art.status === 'published' ? 'Unpublish' : 'Publish' }),
      ] }),
      editing ? jsxs('div', { className: 'grid grid-cols-2 gap-3 pt-2 border-t border-border', children: [
        jsx(Field, { label: 'Title', children: jsx('input', { className: inputCls, value: form.title, onChange: e => setForm({ ...form, title: e.target.value }) }) }),
        jsx(Field, { label: 'Slug', children: jsx('input', { className: inputCls, value: form.slug, onChange: e => setForm({ ...form, slug: e.target.value }) }) }),
        jsx('div', { className: 'col-span-2', children: jsx(Field, { label: 'Description', children: jsx('input', { className: inputCls, value: form.description, onChange: e => setForm({ ...form, description: e.target.value }) }) }) }),
        jsx('div', { className: 'col-span-2 flex gap-2', children: jsx(Btn, { primary: true, disabled: busy, onClick: saveMeta, children: 'Save' }) }),
      ] }) : null,
    ] }),
    jsxs('div', { className: 'rounded-lg border border-border p-4 flex flex-col gap-3', children: [
      jsx('div', { className: 'text-sm font-medium', children: 'Publish a new version' }),
      jsx('div', { className: 'text-xs text-muted-foreground', children: 'The slug URL always serves the newest version. Old versions stay in the list below as records only.' }),
      jsxs('div', { className: 'flex gap-2', children: [
        jsx('input', { className: inputCls, value: path, onChange: e => setPath(e.target.value), placeholder: 'HTML file path on the Hermes server' }),
        jsx(Btn, { primary: true, disabled: busy || !path.trim(), onClick: publish, children: busy ? 'Publishing…' : 'Publish version' }),
      ] }),
      jsx('input', { className: inputCls, value: note, onChange: e => setNote(e.target.value), placeholder: 'Version note (optional)' }),
    ] }),
    jsxs('div', { className: 'rounded-lg border border-border p-4 flex flex-col gap-2', children: [
      jsx('div', { className: 'text-sm font-medium', children: 'Versions' }),
      jsx('div', { className: 'text-xs text-muted-foreground', children: 'Records only — no per-version URLs.' }),
      jsx('table', { className: 'w-full text-xs', children: jsxs('tbody', { children: (art.versions || []).map(v => jsxs('tr', { className: 'border-t border-border/50', children: [
        jsx('td', { className: 'py-1.5 pr-2 text-foreground', children: 'v' + v.version }),
        jsx('td', { className: 'py-1.5 pr-2', children: fmtTime(v.created_at) }),
        jsx('td', { className: 'py-1.5 pr-2', children: fmtBytes(v.bytes) }),
        jsx('td', { className: 'py-1.5 text-muted-foreground', children: v.note || '' }),
      ] }, v.version)) }) }),
    ] }),
    jsxs('div', { className: 'rounded-lg border border-border p-4 flex flex-col gap-2', children: [
      jsx('div', { className: 'text-sm font-medium', children: 'Usage' }),
      jsxs('div', { className: 'text-xs text-muted-foreground', children: [
        'versions: ' + (art.usage?.versions ?? '—') + ' · shares: ' + (art.usage?.shares ?? '—') +
        ' · visitors: ' + (art.usage?.visitors ?? '—') + ' · docs: ' + (art.usage?.docs ?? '—'),
      ] }),
    ] }),
    jsx(Banner, { kind: 'error', children: error, onClose: () => setError('') }),
    jsx(Banner, { kind: 'ok', children: msg, onClose: () => setMsg('') }),
    jsxs('div', { className: 'rounded-lg border border-red-400/30 p-4 flex flex-col gap-2', children: [
      jsx('div', { className: 'text-sm font-medium text-red-300', children: 'Danger zone' }),
      jsx('div', { className: 'text-xs text-muted-foreground', children: 'Deleting removes all versions, share links, visitors and the document data. Hard delete.' }),
      confirmDelete
        ? jsxs('div', { className: 'flex gap-2 items-center', children: [
            jsx('span', { className: 'text-xs text-red-300', children: 'Really delete “' + art.title + '”?' }),
            jsx(Btn, { danger: true, disabled: busy, onClick: doDelete, children: busy ? 'Deleting…' : 'Yes, delete' }),
            jsx(Btn, { onClick: () => setConfirmDelete(false), children: 'Cancel' }),
          ] })
        : jsx('div', { children: jsx(Btn, { danger: true, onClick: () => setConfirmDelete(true), children: 'Delete artifact…' }) }),
    ] }),
  ] })
}

// ── Sharing tab ─────────────────────────────────────────────────────────

function SharingTab({ ctx, art, onChanged }) {
  const [shares, setShares] = useState([])
  const [visitors, setVisitors] = useState([])
  const [label, setLabel] = useState('')
  const [expiry, setExpiry] = useState('never')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [newShare, setNewShare] = useState(null)
  const [confirmRevoke, setConfirmRevoke] = useState(null)

  const load = useCallback(async () => {
    try {
      const [s, v] = await Promise.all([
        api(ctx, 'GET', `/artifacts/${encodeURIComponent(art.id)}/shares`),
        api(ctx, 'GET', `/artifacts/${encodeURIComponent(art.id)}/visitors`),
      ])
      setShares(s.items || [])
      setVisitors(v.items || [])
    } catch (e) { setError(errText(e)) }
  }, [ctx, art.id])

  useEffect(() => { load() }, [load])

  const expirySeconds = () => ({ never: null, '24h': 86400, '7d': 604800, '30d': 2592000 })[expiry]

  const create = async () => {
    setBusy(true); setError(''); setNewShare(null)
    try {
      const body = { label: label || undefined }
      const sec = expirySeconds()
      if (sec) body.expires_in_seconds = sec
      const sh = await api(ctx, 'POST', `/artifacts/${encodeURIComponent(art.id)}/shares`, body)
      setNewShare(sh); setLabel('')
      await load(); onChanged && onChanged()
    } catch (e) { setError(errText(e)) } finally { setBusy(false) }
  }

  const revoke = async (shareId) => {
    setBusy(true); setError('')
    try { await api(ctx, 'DELETE', `/shares/${encodeURIComponent(shareId)}`); setConfirmRevoke(null); await load(); onChanged && onChanged() }
    catch (e) { setError(errText(e)) } finally { setBusy(false) }
  }

  const revokeVisitor = async (vid) => {
    setBusy(true); setError('')
    try { await api(ctx, 'DELETE', `/visitors/${encodeURIComponent(vid)}`); await load(); onChanged && onChanged() }
    catch (e) { setError(errText(e)) } finally { setBusy(false) }
  }

  const activeShares = shares.filter(s => !s.revoked_at)

  return jsxs('div', { className: 'flex flex-col gap-4', children: [
    activeShares.length === 0
      ? jsx(Banner, { kind: 'info', children: 'Not shared — only you can open this artifact.' })
      : jsx(Banner, { kind: 'info', children: `${activeShares.length} active share link${activeShares.length === 1 ? '' : 's'}. Anyone who opens a link gets their own personal link and their own per-visitor data.` }),
    jsx(Banner, { kind: 'error', children: error, onClose: () => setError('') }),

    jsxs('div', { className: 'rounded-lg border border-border p-4 flex flex-col gap-3', children: [
      jsx('div', { className: 'text-sm font-medium', children: 'Create a share link' }),
      jsxs('div', { className: 'flex gap-2 flex-wrap items-end', children: [
        jsx(Field, { label: 'Expiry', children: jsx('select', { className: inputCls, value: expiry, onChange: e => setExpiry(e.target.value), children: [['never', 'Never'], ['24h', '24 hours'], ['7d', '7 days'], ['30d', '30 days']].map(([v, l]) => jsx('option', { value: v, children: l }, v)) }) }),
        jsx(Field, { label: 'Label (optional)', children: jsx('input', { className: inputCls, value: label, onChange: e => setLabel(e.target.value), placeholder: 'for Bijou' }) }),
        jsx(Btn, { primary: true, disabled: busy, onClick: create, children: busy ? 'Creating…' : 'Create link' }),
      ] }),
      newShare ? jsxs('div', { className: 'rounded-md border border-green-400/40 bg-green-500/10 p-3 flex flex-col gap-2 text-xs', children: [
        jsx('div', { className: 'text-green-300 font-medium', children: 'Share link created — copy it now (it is shown only once)' }),
        jsx('code', { className: 'break-all text-foreground', children: newShare.url }),
        jsx('div', { className: 'text-muted-foreground', children: newShare.expires_at ? 'Expires ' + fmtTime(newShare.expires_at) : 'No expiry' }),
        jsxs('div', { className: 'flex gap-2', children: [
          jsx(Btn, { onClick: () => copyText(ctx, newShare.url), children: 'Copy link' }),
          jsx(Btn, { onClick: () => openUrl(ctx, newShare.url), children: 'Open' }),
          jsx(Btn, { onClick: () => setNewShare(null), children: 'Dismiss' }),
        ] }),
      ] }) : null,
    ] }),

    jsxs('div', { className: 'rounded-lg border border-border p-4 flex flex-col gap-2', children: [
      jsx('div', { className: 'text-sm font-medium', children: 'Share links' }),
      shares.length === 0 ? jsx('div', { className: 'text-xs text-muted-foreground', children: 'No share links yet.' }) :
      jsxs('table', { className: 'w-full text-xs', children: [
        jsx('thead', { children: jsxs('tr', { className: 'text-muted-foreground text-left', children: ['Label', 'Created', 'Expires', 'Uses', 'Visitors', 'Last used', ''].map(h => jsx('th', { className: 'py-1 pr-2 font-normal', children: h }, h)) }) }),
        jsx('tbody', { children: shares.map(s => jsxs('tr', { className: cn('border-t border-border/50', s.revoked_at ? 'opacity-50' : ''), children: [
          jsx('td', { className: 'py-1.5 pr-2', children: s.label || '—' }),
          jsx('td', { className: 'py-1.5 pr-2', children: fmtTime(s.created_at) }),
          jsx('td', { className: 'py-1.5 pr-2', children: s.expires_at ? fmtTime(s.expires_at) : 'never' }),
          jsx('td', { className: 'py-1.5 pr-2', children: s.uses }),
          jsx('td', { className: 'py-1.5 pr-2', children: s.visitors ?? 0 }),
          jsx('td', { className: 'py-1.5 pr-2', children: s.last_used_at ? fmtTime(s.last_used_at) : '—' }),
          jsx('td', { className: 'py-1.5', children: s.revoked_at ? jsx('span', { className: 'text-muted-foreground', children: 'revoked' }) :
            (confirmRevoke === s.id
              ? jsxs('div', { className: 'flex gap-1', children: [
                  jsx(Btn, { danger: true, disabled: busy, onClick: () => revoke(s.id), children: 'Confirm revoke' }),
                  jsx(Btn, { onClick: () => setConfirmRevoke(null), children: 'Cancel' }),
                ] })
              : jsx(Btn, { danger: true, onClick: () => setConfirmRevoke(s.id), children: 'Revoke' })) }),
        ] }, s.id)) }),
      ] }),
    ] }),

    jsxs('div', { className: 'rounded-lg border border-border p-4 flex flex-col gap-2', children: [
      jsx('div', { className: 'text-sm font-medium', children: 'Visitors' }),
      visitors.length === 0 ? jsx('div', { className: 'text-xs text-muted-foreground', children: 'Nobody has opened a share link yet.' }) :
      jsxs('table', { className: 'w-full text-xs', children: [
        jsx('thead', { children: jsxs('tr', { className: 'text-muted-foreground text-left', children: ['Visitor', 'Link', 'Created', 'Last seen', 'Docs', ''].map(h => jsx('th', { className: 'py-1 pr-2 font-normal', children: h }, h)) }) }),
        jsx('tbody', { children: visitors.map(v => jsxs('tr', { className: cn('border-t border-border/50', v.revoked_at ? 'opacity-50' : ''), children: [
          jsx('td', { className: 'py-1.5 pr-2 font-mono', children: v.id }),
          jsx('td', { className: 'py-1.5 pr-2 font-mono', children: v.share_id }),
          jsx('td', { className: 'py-1.5 pr-2', children: fmtTime(v.created_at) }),
          jsx('td', { className: 'py-1.5 pr-2', children: v.last_seen_at ? fmtTime(v.last_seen_at) : '—' }),
          jsx('td', { className: 'py-1.5 pr-2', children: v.docs ?? 0 }),
          jsx('td', { className: 'py-1.5', children: v.revoked_at ? jsx('span', { className: 'text-muted-foreground', children: 'revoked' }) :
            jsx(Btn, { danger: true, disabled: busy, onClick: () => revokeVisitor(v.id), children: 'Revoke' }) }),
        ] }, v.id)) }),
      ] }),
    ] }),
  ] })
}

// ── Data tab ────────────────────────────────────────────────────────────

function DataTab({ ctx, art, onChanged }) {
  const [overview, setOverview] = useState(null)
  const [scope, setScope] = useState('common')
  const [visitors, setVisitors] = useState([])
  const [visitorId, setVisitorId] = useState('owner')
  const [collection, setCollection] = useState('')
  const [docs, setDocs] = useState([])
  const [next, setNext] = useState(null)
  const [selectedDoc, setSelectedDoc] = useState(null)
  const [editor, setEditor] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  const [confirmReset, setConfirmReset] = useState(null)

  const loadOverview = useCallback(async () => {
    try {
      const [ov, vs] = await Promise.all([
        api(ctx, 'GET', `/artifacts/${encodeURIComponent(art.id)}/db`),
        api(ctx, 'GET', `/artifacts/${encodeURIComponent(art.id)}/visitors`),
      ])
      setOverview(ov); setVisitors(vs.items || [])
    } catch (e) { setError(errText(e)) }
  }, [ctx, art.id])

  useEffect(() => { loadOverview() }, [loadOverview])

  const collections = overview ? (overview.collections[scope] || []) : []

  useEffect(() => {
    if (!collection && collections.length) setCollection(collections[0].name)
    if (collection && collections.length && !collections.some(c => c.name === collection)) setCollection(collections[0].name)
  }, [scope, overview])

  const loadDocs = useCallback(async (cursor) => {
    if (!collection) { setDocs([]); setNext(null); return }
    setError('')
    try {
      const qs = new URLSearchParams({ limit: '50' })
      if (cursor) qs.set('cursor', cursor)
      if (scope === 'user' && visitorId) qs.set('visitor_id', visitorId)
      const res = await api(ctx, 'GET', `/artifacts/${encodeURIComponent(art.id)}/db/${scope}/${encodeURIComponent(collection)}?${qs.toString()}`)
      setDocs(cursor ? [...docs, ...(res.items || [])] : (res.items || []))
      setNext(res.next)
    } catch (e) { setError(errText(e)) }
  }, [ctx, art.id, scope, collection, visitorId])

  useEffect(() => { setSelectedDoc(null); setEditor(''); loadDocs(null) }, [loadDocs])

  const selectDoc = (d) => {
    setSelectedDoc(d)
    setEditor(JSON.stringify(d.body, null, 2))
    setMsg('')
  }

  const saveDoc = async () => {
    setError(''); setMsg('')
    let parsed
    try { parsed = JSON.parse(editor) } catch (e) { setError('Invalid JSON: ' + e.message); return }
    setBusy(true)
    try {
      const qs = scope === 'user' && visitorId ? `?visitor_id=${encodeURIComponent(visitorId)}` : ''
      const headers = selectedDoc && selectedDoc.rev != null ? { 'If-Match': String(selectedDoc.rev) } : undefined
      await api(ctx, 'PUT', `/artifacts/${encodeURIComponent(art.id)}/db/${scope}/${encodeURIComponent(collection)}/${encodeURIComponent(selectedDoc.id)}${qs}`, parsed, headers)
      setMsg('Saved.')
      await loadDocs(null); await loadOverview(); onChanged && onChanged()
    } catch (e) { setError(errText(e)) } finally { setBusy(false) }
  }

  const deleteDoc = async () => {
    if (!selectedDoc) return
    setBusy(true); setError('')
    try {
      const qs = scope === 'user' && visitorId ? `?visitor_id=${encodeURIComponent(visitorId)}` : ''
      await api(ctx, 'DELETE', `/artifacts/${encodeURIComponent(art.id)}/db/${scope}/${encodeURIComponent(collection)}/${encodeURIComponent(selectedDoc.id)}${qs}`)
      setSelectedDoc(null); setEditor('')
      await loadDocs(null); await loadOverview(); onChanged && onChanged()
    } catch (e) { setError(errText(e)) } finally { setBusy(false) }
  }

  const doReset = async (kind) => {
    setBusy(true); setError(''); setMsg('')
    try {
      const body = kind === 'all' ? {} : kind === 'collection' ? { scope, collection } : { scope, visitor_id: visitorId }
      const res = await api(ctx, 'POST', `/artifacts/${encodeURIComponent(art.id)}/db:reset`, body)
      setMsg(`Reset complete — ${res.docs_deleted} document(s) removed.`)
      setConfirmReset(null); setSelectedDoc(null); setEditor('')
      await loadDocs(null); await loadOverview(); onChanged && onChanged()
    } catch (e) { setError(errText(e)) } finally { setBusy(false) }
  }

  return jsxs('div', { className: 'flex flex-col gap-3', children: [
    jsx(Banner, { kind: 'info', children: 'Two stores: common data (everyone sees the same docs) and per-visitor data (each visitor has their own docs).' }),
    jsx(Banner, { kind: 'error', children: error, onClose: () => setError('') }),
    jsx(Banner, { kind: 'ok', children: msg, onClose: () => setMsg('') }),
    jsxs('div', { className: 'flex gap-2 items-end flex-wrap', children: [
      jsx(Field, { label: 'Store', children: jsx('select', { className: inputCls, value: scope, onChange: e => { setScope(e.target.value); setCollection(''); setSelectedDoc(null) }, children: [
        jsx('option', { value: 'common', children: 'Common (db)' }),
        jsx('option', { value: 'user', children: 'Per-visitor (myDb)' }),
      ] }) }),
      scope === 'user' ? jsx(Field, { label: 'Visitor', children: jsx('select', { className: inputCls, value: visitorId, onChange: e => { setVisitorId(e.target.value); setSelectedDoc(null) }, children: [
        jsx('option', { value: 'owner', children: 'owner (page preview)' }),
        ...visitors.map(v => jsx('option', { value: v.id, children: v.id + (v.revoked_at ? ' (revoked)' : '') }, v.id)),
      ] }) }) : null,
      jsx(Field, { label: 'Collection', children: jsx('select', { className: inputCls, value: collection, onChange: e => { setCollection(e.target.value); setSelectedDoc(null) }, children: [
        ...(collections.length ? collections.map(c => jsx('option', { value: c.name, children: `${c.name} (${c.docs})` }, c.name)) : [jsx('option', { value: '', children: '— empty —' }, '__empty')]),
      ] }) }),
      jsx(Btn, { onClick: () => { loadOverview(); loadDocs(null) }, children: 'Refresh' }),
    ] }),
    overview ? jsxs('div', { className: 'text-xs text-muted-foreground', children: ['total docs: ' + overview.docs + ' · ' + fmtBytes(overview.bytes)] }) : null,
    jsxs('div', { className: 'flex gap-2 flex-wrap', children: [
      confirmReset
        ? jsxs('div', { className: 'flex gap-2 items-center text-xs', children: [
            jsx('span', { className: 'text-red-300', children: confirmReset === 'all' ? 'Reset EVERYTHING for this artifact?' : confirmReset === 'collection' ? `Reset collection “${collection}” in ${scope}?` : `Reset ${visitorId}'s per-visitor docs?` }),
            jsx(Btn, { danger: true, disabled: busy, onClick: () => doReset(confirmReset), children: 'Yes, reset' }),
            jsx(Btn, { onClick: () => setConfirmReset(null), children: 'Cancel' }),
          ] })
        : jsxs('div', { className: 'flex gap-2 flex-wrap', children: [
            jsx(Btn, { disabled: !collection, onClick: () => setConfirmReset('collection'), children: 'Reset collection…' }),
            scope === 'user' ? jsx(Btn, { disabled: !visitorId, onClick: () => setConfirmReset('visitor'), children: 'Reset visitor data…' }) : null,
            jsx(Btn, { danger: true, onClick: () => setConfirmReset('all'), children: 'Reset everything…' }),
          ] }),
    ] }),
    jsxs('div', { className: 'grid grid-cols-2 gap-3', children: [
      jsxs('div', { className: 'rounded-lg border border-border p-3 flex flex-col gap-2 min-w-0', children: [
        jsx('div', { className: 'text-xs font-medium', children: `Documents${collection ? ' — ' + collection : ''}` }),
        !docs.length ? jsx('div', { className: 'text-xs text-muted-foreground', children: 'No documents here.' }) :
        jsxs('div', { className: 'flex flex-col max-h-96 overflow-y-auto', children: [
          docs.map(d => jsxs('button', {
            type: 'button', onClick: () => selectDoc(d),
            className: cn('text-left text-xs px-2 py-1.5 rounded-md hover:bg-muted/50', selectedDoc && selectedDoc.id === d.id && selectedDoc.rev === d.rev ? 'bg-muted/60' : ''),
            children: [jsx('div', { className: 'font-mono text-foreground truncate', children: d.id }), jsx('div', { className: 'text-muted-foreground', children: 'rev ' + d.rev + ' · ' + fmtTime(d.updated_at) })],
          }, d.id + ':' + d.rev)),
          next ? jsx(Btn, { onClick: () => loadDocs(next), children: 'Load more' }) : null,
        ] }),
      ] }),
      jsxs('div', { className: 'rounded-lg border border-border p-3 flex flex-col gap-2 min-w-0', children: [
        jsx('div', { className: 'text-xs font-medium', children: selectedDoc ? 'Document — ' + selectedDoc.id : 'Select a document' }),
        selectedDoc ? jsxs('div', { className: 'flex flex-col gap-2', children: [
          jsx('textarea', { className: 'w-full h-64 rounded-md border border-border bg-transparent p-2 font-mono text-xs text-foreground outline-none focus:border-primary', value: editor, onChange: e => setEditor(e.target.value), spellCheck: false }),
          jsxs('div', { className: 'flex gap-2', children: [
            jsx(Btn, { primary: true, disabled: busy, onClick: saveDoc, children: busy ? 'Saving…' : 'Save' }),
            jsx(Btn, { danger: true, disabled: busy, onClick: deleteDoc, children: 'Delete' }),
          ] }),
        ] }) : jsx('div', { className: 'text-xs text-muted-foreground', children: 'Pick a document from the list to view or edit its JSON body.' }),
      ] }),
    ] }),
  ] })
}

// ── Activity tab (per-artifact audit) ──────────────────────────────────

function EventsTable({ events }) {
  if (!events.length) return jsx('div', { className: 'text-xs text-muted-foreground', children: 'No events.' })
  return jsxs('table', { className: 'w-full text-xs', children: [
    jsx('thead', { children: jsxs('tr', { className: 'text-muted-foreground text-left', children: ['When', 'Kind', 'Actor', 'Detail'].map(h => jsx('th', { className: 'py-1 pr-2 font-normal', children: h }, h)) }) }),
    jsx('tbody', { children: events.map(e => jsxs('tr', { className: 'border-t border-border/50 align-top', children: [
      jsx('td', { className: 'py-1 pr-2 whitespace-nowrap', children: fmtTime(e.ts) }),
      jsx('td', { className: 'py-1 pr-2 font-mono', children: e.kind }),
      jsx('td', { className: 'py-1 pr-2', children: e.actor + (e.visitor_id ? ' · ' + e.visitor_id : '') }),
      jsx('td', { className: 'py-1 font-mono text-muted-foreground break-all', children: e.detail ? JSON.stringify(e.detail) : '' }),
    ] }, e.id)) }),
  ] })
}

function ActivityTab({ ctx, art }) {
  const [events, setEvents] = useState([])
  const [error, setError] = useState('')
  const load = useCallback(async () => {
    try {
      const res = await api(ctx, 'GET', `/artifacts/${encodeURIComponent(art.id)}/events?limit=100`)
      setEvents(res.items || [])
    } catch (e) { setError(errText(e)) }
  }, [ctx, art.id])
  useEffect(() => { load() }, [load])
  return jsxs('div', { className: 'flex flex-col gap-2', children: [
    jsx(Banner, { kind: 'error', children: error, onClose: () => setError('') }),
    jsx('div', { children: jsx(Btn, { onClick: load, children: 'Refresh' }) }),
    jsxs('div', { className: 'rounded-lg border border-border p-3 overflow-x-auto', children: [jsx(EventsTable, { events })] }),
  ] })
}

// ── Audit view (global) ─────────────────────────────────────────────────

function AuditView({ ctx, artifacts }) {
  const [events, setEvents] = useState([])
  const [next, setNext] = useState(null)
  const [kind, setKind] = useState('')
  const [artifactFilter, setArtifactFilter] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const load = useCallback(async (cursor) => {
    setBusy(true); setError('')
    try {
      const qs = new URLSearchParams({ limit: '100' })
      if (kind) qs.set('kind', kind)
      if (artifactFilter) qs.set('artifact_id', artifactFilter)
      if (cursor) qs.set('cursor', cursor)
      const res = await api(ctx, 'GET', `/events?${qs.toString()}`)
      setEvents(cursor ? [...events, ...(res.items || [])] : (res.items || []))
      setNext(res.next)
    } catch (e) { setError(errText(e)) } finally { setBusy(false) }
  }, [ctx, kind, artifactFilter, events])

  useEffect(() => { load(null) }, [kind, artifactFilter])

  const kinds = ['', 'artifact.create', 'artifact.publish_version', 'artifact.update', 'artifact.unpublish', 'artifact.delete', 'data.write', 'data.delete', 'data.reset', 'share.create', 'share.revoke', 'share.redeem', 'visitor.create', 'visitor.revoke', 'auth.denied']

  return jsxs('div', { className: 'flex flex-col gap-3', children: [
    jsx(Banner, { kind: 'error', children: error, onClose: () => setError('') }),
    jsxs('div', { className: 'flex gap-2 items-end flex-wrap', children: [
      jsx(Field, { label: 'Kind', children: jsx('select', { className: inputCls, value: kind, onChange: e => setKind(e.target.value), children: kinds.map(k => jsx('option', { value: k, children: k || 'All kinds' }, k)) }) }),
      jsx(Field, { label: 'Artifact', children: jsx('select', { className: inputCls, value: artifactFilter, onChange: e => setArtifactFilter(e.target.value), children: [jsx('option', { value: '', children: 'All artifacts' }, '__all'), ...artifacts.map(a => jsx('option', { value: a.id, children: a.title + ' (' + a.slug + ')' }, a.id))] }) }),
      jsx(Btn, { onClick: () => load(null), disabled: busy, children: busy ? 'Loading…' : 'Refresh' }),
    ] }),
    jsxs('div', { className: 'rounded-lg border border-border p-3 overflow-x-auto', children: [
      jsx(EventsTable, { events }),
      next ? jsxs('div', { className: 'pt-2', children: [jsx(Btn, { onClick: () => load(next), disabled: busy, children: 'Load more' })] }) : null,
    ] }),
  ] })
}

// ── Artifact detail ─────────────────────────────────────────────────────

function ArtifactDetail({ ctx, artId, onBack, onDeleted, onListChanged }) {
  const [art, setArt] = useState(null)
  const [tab, setTab] = useState('overview')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)

  const load = useCallback(async () => {
    setError('')
    try {
      const data = await api(ctx, 'GET', `/artifacts/${encodeURIComponent(artId)}`)
      setArt(data)
      setLoading(false)
    } catch (e) { setError(errText(e)); setLoading(false) }
  }, [ctx, artId])

  useEffect(() => { load() }, [load])

  if (loading) return jsx('div', { className: 'text-sm text-muted-foreground p-4', children: 'Loading…' })
  if (!art) return jsxs('div', { className: 'flex flex-col gap-3 p-4', children: [
    jsx(Banner, { kind: 'error', children: error || 'Not found' }),
    jsx('div', { children: jsx(Btn, { onClick: onBack, children: '← Back' }) }),
  ] })

  return jsxs('div', { className: 'flex flex-col gap-4', children: [
    jsxs('div', { className: 'flex items-center gap-3 flex-wrap', children: [
      jsx(Btn, { onClick: onBack, children: '← All artifacts' }),
      jsx('div', { className: 'text-base font-semibold truncate', children: art.title }),
      jsx('code', { className: 'text-xs text-muted-foreground', children: art.slug }),
    ] }),
    jsxs('div', { className: 'flex gap-1 border-b border-border flex-wrap', children: [
      jsx(Tab, { active: tab === 'overview', onClick: () => setTab('overview'), children: 'Overview' }),
      jsx(Tab, { active: tab === 'sharing', onClick: () => setTab('sharing'), children: 'Sharing' }),
      jsx(Tab, { active: tab === 'data', onClick: () => setTab('data'), children: 'Data' }),
      jsx(Tab, { active: tab === 'activity', onClick: () => setTab('activity'), children: 'Activity' }),
    ] }),
    tab === 'overview' ? jsx(OverviewTab, { ctx, art, reload: load, onDelete: () => { onListChanged && onListChanged(); onDeleted() } }) : null,
    tab === 'sharing' ? jsx(SharingTab, { ctx, art, onChanged: () => { load(); onListChanged && onListChanged() } }) : null,
    tab === 'data' ? jsx(DataTab, { ctx, art, onChanged: () => { load(); onListChanged && onListChanged() } }) : null,
    tab === 'activity' ? jsx(ActivityTab, { ctx, art }) : null,
  ] })
}

// ── Main page ───────────────────────────────────────────────────────────

function ArtifactsPage({ ctx }) {
  const [artifacts, setArtifacts] = useState([])
  const [config, setConfig] = useState(null)
  const [selected, setSelected] = useState(null)
  const [creating, setCreating] = useState(false)
  const [audit, setAudit] = useState(false)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [notice, setNotice] = useState('')

  const load = useCallback(async () => {
    setError('')
    try {
      const [cfg, res] = await Promise.all([api(ctx, 'GET', '/config'), api(ctx, 'GET', '/artifacts')])
      setConfig(cfg); setArtifacts(res.items || []); setLoading(false)
    } catch (e) { setError(errText(e)); setLoading(false) }
  }, [ctx])

  useEffect(() => { load() }, [load])

  const body = () => {
    if (selected) return jsx(ArtifactDetail, { ctx, artId: selected, onBack: () => { setSelected(null); load() }, onDeleted: () => { setSelected(null); load() }, onListChanged: load })
    if (audit) return jsx(AuditView, { ctx, artifacts })
    if (creating) return jsx(CreateForm, { ctx, onCancel: () => setCreating(false), onCreated: (art) => { setCreating(false); setNotice(`Published “${art.title}” at ${art.url}`); load(); setSelected(art.id) } })
    return jsxs('div', { className: 'flex flex-col gap-3', children: [
      jsxs('div', { className: 'flex gap-2', children: [
        jsx(Btn, { primary: true, onClick: () => { setCreating(true); setAudit(false) }, children: '+ Publish artifact' }),
        jsx(Btn, { onClick: () => { setAudit(true); setCreating(false) }, children: 'Audit log' }),
        jsx(Btn, { onClick: load, children: 'Refresh' }),
      ] }),
      loading ? jsx('div', { className: 'text-sm text-muted-foreground', children: 'Loading…' }) :
      artifacts.length === 0 ? jsxs('div', { className: 'rounded-lg border border-border p-6 text-center text-sm text-muted-foreground', children: [
        jsx('div', { className: 'text-foreground font-medium mb-1', children: 'No artifacts yet' }),
        jsx('div', { children: 'Ask Hermes to publish an HTML page, or use “Publish artifact” above.' }),
      ] }) :
      jsxs('div', { className: 'rounded-lg border border-border overflow-hidden', children: [
        jsx('table', { className: 'w-full text-xs', children: [
          jsx('thead', { children: jsxs('tr', { className: 'text-muted-foreground text-left bg-muted/30', children: ['Title', 'Slug', 'Status', 'Ver', 'Shares', 'Visitors', 'Docs', 'Updated'].map(h => jsx('th', { className: 'px-3 py-2 font-normal', children: h }, h)) }) }),
          jsx('tbody', { children: artifacts.map(a => jsxs('tr', { className: 'border-t border-border/50 hover:bg-muted/30 cursor-pointer', onClick: () => setSelected(a.id), children: [
            jsx('td', { className: 'px-3 py-2 text-foreground font-medium', children: a.title }),
            jsx('td', { className: 'px-3 py-2 font-mono text-muted-foreground', children: a.slug }),
            jsx('td', { className: 'px-3 py-2', children: a.status }),
            jsx('td', { className: 'px-3 py-2', children: 'v' + a.current_version }),
            jsx('td', { className: 'px-3 py-2', children: a.shares ?? 0 }),
            jsx('td', { className: 'px-3 py-2', children: a.visitors ?? 0 }),
            jsx('td', { className: 'px-3 py-2', children: a.docs ?? 0 }),
            jsx('td', { className: 'px-3 py-2 text-muted-foreground whitespace-nowrap', children: fmtTime(a.updated_at) }),
          ] }, a.id)) }),
        ] }),
      ] }),
    ] })
  }

  return jsxs('div', { className: 'flex flex-col gap-4 p-5 h-full overflow-y-auto', children: [
    jsxs('div', { className: 'flex items-center justify-between gap-3 flex-wrap', children: [
      jsxs('div', { children: [
        jsx('div', { className: 'text-lg font-semibold', children: 'Artifacts' }),
        jsx('div', { className: 'text-xs text-muted-foreground', children: 'Self-hosted HTML pages with a small document store and share links.' }),
      ] }),
      config && config.configured === false ? jsx(Badge, { children: 'artifactd token missing' }) : null,
    ] }),
    jsx(Banner, { kind: 'error', children: error, onClose: () => setError('') }),
    jsx(Banner, { kind: 'ok', children: notice, onClose: () => setNotice('') }),
    config && config.configured === false
      ? jsx(Banner, { kind: 'info', children: 'artifactd is not configured for this Hermes install: set ARTIFACTS_ADMIN_TOKEN (and ARTIFACTS_BASE_URL if artifactd is not at ' + (config.base_url || 'http://artifactd:9131') + ').' })
      : null,
    body(),
  ] })
}

export default {
  id: ID,
  name: 'Artifacts',
  defaultEnabled: true,
  register(ctx) {
    ctx.registerMany([
      {
        id: 'page',
        area: ROUTES_AREA,
        data: { path: PAGE },
        render: () => jsx(ArtifactsPage, { ctx }),
      },
      {
        id: 'nav',
        area: SIDEBAR_NAV_AREA,
        data: { path: PAGE, label: 'Artifacts', codicon: 'archive' },
      },
      {
        id: 'open',
        area: PALETTE_AREA,
        data: {
          id: ID + '.open',
          label: 'Open Artifacts (published)',
          keywords: ['artifacts', 'publish', 'html', 'share'],
          run: () => host.navigate(PAGE),
        },
      },
    ])
  },
}
