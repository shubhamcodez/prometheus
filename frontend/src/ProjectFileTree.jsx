import { useCallback, useId, useMemo, useRef, useState } from 'react'
import { Icon } from './icons'

function buildTree(rootLabel, fileRelPaths) {
  const root = { name: rootLabel, path: '', kind: 'dir', children: [] }
  const childMaps = new WeakMap()
  const childByName = (parent, name) => childMaps.get(parent)?.get(name)
  const rememberChild = (parent, child) => {
    let m = childMaps.get(parent)
    if (!m) {
      m = new Map()
      childMaps.set(parent, m)
    }
    m.set(child.name, child)
  }
  const sorted = [...fileRelPaths].sort((a, b) =>
    a.localeCompare(b, undefined, { sensitivity: 'base' }),
  )
  for (const raw of sorted) {
    const isDirPath = String(raw).endsWith('/')
    const parts = String(raw)
      .replace(/\/+$/, '')
      .split('/')
      .filter(Boolean)
    if (!parts.length) continue
    let node = root
    let acc = []
    for (let i = 0; i < parts.length; i++) {
      const part = parts[i]
      const isFile = !isDirPath && i === parts.length - 1
      acc.push(part)
      const subPath = acc.join('/')
      if (!node.children) node.children = []
      let child = childByName(node, part)
      if (!child) {
        child = {
          name: part,
          path: subPath,
          kind: isFile ? 'file' : 'dir',
          children: isFile ? undefined : [],
        }
        node.children.push(child)
        rememberChild(node, child)
      } else if (!isFile && child.kind === 'file') {
        child.kind = 'dir'
        child.children = child.children || []
      }
      node = child
    }
  }
  function sortCh(n) {
    if (!n.children) return
    n.children.sort((a, b) => {
      if (a.kind !== b.kind) return a.kind === 'dir' ? -1 : 1
      return a.name.localeCompare(b.name, undefined, { sensitivity: 'base' })
    })
    n.children.forEach(sortCh)
  }
  sortCh(root)
  return root
}

const FILE_ICON_NAMES = {
  code: 'fileCode',
  markup: 'fileHtml',
  json: 'fileCode',
  doc: 'fileText',
  config: 'file',
  image: 'fileImage',
  git: 'branch',
  docker: 'cube',
  file: 'file',
}

function fileKind(name) {
  const base = String(name).toLowerCase()
  if (base === '.env' || base.startsWith('.env.')) return 'config'
  if (base === '.gitignore' || base === '.gitattributes' || base === '.gitmodules') return 'git'
  if (base === 'dockerfile' || base.endsWith('.dockerfile') || base === '.dockerignore') return 'docker'
  if (/\.(md|mdx|markdown|txt|rst)$/.test(base)) return 'doc'
  if (/\.(json|jsonc|json5)$/.test(base)) return 'json'
  if (/\.(png|jpe?g|gif|webp|svg|ico|bmp|avif)$/.test(base)) return 'image'
  if (/\.(ya?ml|toml|ini|cfg|conf|lock)$/.test(base)) return 'config'
  if (/\.(html?|css|scss|sass|less|vue|svelte)$/.test(base)) return 'markup'
  if (/\.(jsx?|tsx?|mjs|cjs|mts|cts|pyw?|rb|go|rs|java|kt|swift|c|h|cc|cpp|hpp|cs|php|pl|lua|r|sh|bash|ps1|bat|cmd|sql)$/.test(base)) {
    return 'code'
  }
  return 'file'
}

function FileIcon({ name }) {
  const kind = fileKind(name)
  return (
    <span className={`file-icon file-icon--${kind}`} aria-hidden>
      <Icon name={FILE_ICON_NAMES[kind]} size={16} />
    </span>
  )
}

function FolderIcon({ open }) {
  return (
    <span className={`file-icon file-icon--folder${open ? ' is-open' : ''}`} aria-hidden>
      <Icon name={open ? 'folderOpen' : 'folder'} size={16} />
    </span>
  )
}

function Chevron() {
  return (
    <span className="repo-file-tree__chev" aria-hidden>
      <Icon name="chevronRight" size={12} />
    </span>
  )
}

function ProjectFileTreeView({ rootLabel, relPaths, onFileOpen, activePath }) {
  const treeId = useId()
  const scrollRef = useRef(null)
  const tree = useMemo(
    () => (rootLabel && relPaths?.length ? buildTree(rootLabel, relPaths) : null),
    [rootLabel, relPaths],
  )
  const [expanded, setExpanded] = useState(() => new Set(['']))
  const [focusPath, setFocusPath] = useState(null)

  const toggle = useCallback((path) => {
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(path)) next.delete(path)
      else next.add(path)
      return next
    })
  }, [])

  const fileCount = useMemo(
    () => (relPaths || []).filter((p) => !String(p).endsWith('/')).length,
    [relPaths],
  )

  const rootOpen = expanded.has('')
  const rows = useMemo(() => {
    const out = []
    const walk = (nodes, depth, parent) => {
      for (const node of nodes) {
        out.push({ node, depth, parent })
        if (node.kind === 'dir' && expanded.has(node.path) && node.children?.length) {
          walk(node.children, depth + 1, node.path)
        }
      }
    }
    if (tree && expanded.has('')) walk(tree.children || [], 0, null)
    return out
  }, [tree, expanded])

  if (!tree?.children?.length) return null

  const tabPath = rows.some((r) => r.node.path === focusPath)
    ? focusPath
    : (rows.find((r) => r.node.path === activePath) ?? rows[0])?.node.path

  const activate = (node) => {
    if (node.kind === 'dir') toggle(node.path)
    else onFileOpen?.(node.path)
  }

  const onRowKeyDown = (e, index) => {
    const row = rows[index]
    const isDir = row.node.kind === 'dir'
    const open = isDir && expanded.has(row.node.path)
    let target = -1
    switch (e.key) {
      case 'ArrowDown':
        target = Math.min(index + 1, rows.length - 1)
        break
      case 'ArrowUp':
        target = Math.max(index - 1, 0)
        break
      case 'Home':
        target = 0
        break
      case 'End':
        target = rows.length - 1
        break
      case 'ArrowRight':
        if (isDir && !open) toggle(row.node.path)
        else if (isDir && rows[index + 1]?.depth > row.depth) target = index + 1
        break
      case 'ArrowLeft':
        if (open) toggle(row.node.path)
        else if (row.parent != null) target = rows.findIndex((r) => r.node.path === row.parent)
        break
      case 'Enter':
      case ' ':
        activate(row.node)
        break
      default:
        return
    }
    e.preventDefault()
    if (target >= 0 && target !== index) scrollRef.current?.children[target]?.focus()
  }

  return (
    <div className="repo-file-tree">
      <button
        type="button"
        className="repo-file-tree__toolbar"
        aria-expanded={rootOpen}
        aria-controls={treeId}
        onClick={() => toggle('')}
      >
        <Chevron />
        <span className="repo-file-tree__toolbar-title">Files</span>
        <span className="repo-file-tree__count">
          {fileCount} {fileCount === 1 ? 'file' : 'files'}
        </span>
      </button>
      <div
        ref={scrollRef}
        id={treeId}
        className="repo-file-tree__scroll"
        role="tree"
        aria-label="Project files"
        hidden={!rootOpen}
      >
        {rows.map((row, index) => {
          const { node, depth } = row
          const isDir = node.kind === 'dir'
          const open = isDir && expanded.has(node.path)
          const active = !isDir && activePath === node.path
          return (
            <div
              key={node.path}
              className={`repo-file-tree__row repo-file-tree__row--${isDir ? 'dir' : 'file'}${active ? ' is-active' : ''}`}
              style={{ '--depth': depth }}
              role="treeitem"
              aria-level={depth + 1}
              aria-expanded={isDir ? open : undefined}
              aria-selected={active || undefined}
              tabIndex={node.path === tabPath ? 0 : -1}
              title={node.path}
              onClick={() => activate(node)}
              onFocus={() => setFocusPath(node.path)}
              onKeyDown={(e) => onRowKeyDown(e, index)}
            >
              {isDir ? <Chevron /> : <span className="repo-file-tree__chev" aria-hidden />}
              {isDir ? <FolderIcon open={open} /> : <FileIcon name={node.name} />}
              <span className="repo-file-tree__name">{node.name}</span>
            </div>
          )
        })}
      </div>
    </div>
  )
}

/** VS Code–style explorer for indexed / linked project files. */
export function ProjectFileTree({ rootLabel, relPaths, onFileOpen, activePath }) {
  const label = rootLabel?.trim() || ''
  return (
    <ProjectFileTreeView
      key={label}
      rootLabel={label}
      relPaths={relPaths}
      onFileOpen={onFileOpen}
      activePath={activePath}
    />
  )
}

ProjectFileTree.FileIcon = FileIcon
