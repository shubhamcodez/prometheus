import { defaultUrlTransform } from 'react-markdown'

/** Embedded charts from the coding agent sandbox use raster data:image/... URLs.
 *  SVG data URLs stay out: they can carry script. */
export function markdownUrlTransform(url) {
  if (typeof url === 'string' && /^data:image\/(png|jpe?g|gif|webp);/i.test(url)) return url
  return defaultUrlTransform(url)
}
