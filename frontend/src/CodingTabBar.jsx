import { Icon } from './icons'
import { ProjectFileTree } from './ProjectFileTree'

/** Editor tab strip for Coding mode. Presentational: state lives in the owner (see codingEditorState.js). */
export function CodingTabBar({ tabs, activePath, onSelect, onClose }) {
  if (!tabs?.length) return null
  return (
    <div className="coding-tab-bar" role="tablist" aria-label="Open files">
      {tabs.map((tab) => {
        const active = tab.relPath === activePath
        const name = String(tab.relPath).split('/').pop() || tab.title
        const cls = [
          'coding-tab',
          active ? 'coding-tab--active' : '',
          tab.dirty ? 'coding-tab--dirty' : '',
        ]
          .filter(Boolean)
          .join(' ')
        return (
          <div
            key={tab.relPath}
            className={cls}
            role="tab"
            tabIndex={active ? 0 : -1}
            aria-selected={active}
            title={tab.relPath}
            onClick={() => onSelect?.(tab.relPath)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault()
                onSelect?.(tab.relPath)
              }
            }}
            onAuxClick={(e) => {
              if (e.button === 1) {
                e.preventDefault()
                onClose?.(tab.relPath)
              }
            }}
          >
            <ProjectFileTree.FileIcon name={name} />
            <span className="coding-tab__name">{name}</span>
            {tab.dirty ? (
              <span className="coding-tab__dirty" title="Unsaved changes">
                <span className="sr-only">Unsaved changes</span>
              </span>
            ) : null}
            <button
              type="button"
              className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm coding-tab__close"
              aria-label={`Close ${name}`}
              title="Close"
              onClick={(e) => {
                e.stopPropagation()
                onClose?.(tab.relPath)
              }}
            >
              <Icon name="x" />
            </button>
          </div>
        )
      })}
    </div>
  )
}

export default CodingTabBar
