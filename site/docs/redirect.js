// Redirects old trailing-slash addresses (such as /docs/parsing/) to the same address without the slash.
const path = location.pathname
if (path.length > 1 && path.endsWith('/')) {
  const trimmed = path.replace(/\/+$/, '')
  if (trimmed && trimmed !== '/docs') {
    location.replace(trimmed + location.search + location.hash)
  }
}
