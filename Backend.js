.pragma library

function safeDisplay(value, maxLength) {
  return String(value === undefined || value === null ? "" : value).replace(/[<>]/g, "").slice(0, maxLength || 256)
}

function profileId() {
  return "p" + Date.now().toString(36) + Math.floor(Math.random() * 0xffffff).toString(36)
}

function elapsedSince(epochSeconds, nowSeconds) {
  var seconds = Math.max(0, Math.floor(nowSeconds - Number(epochSeconds || 0)))
  var hours = Math.floor(seconds / 3600)
  var minutes = Math.floor((seconds % 3600) / 60)
  return [hours, minutes, seconds % 60].map(v => String(v).padStart(2, "0")).join(":")
}

function ipv4(value) {
  var parts = value.split(".")
  return parts.length === 4 && parts.every(p => /^(0|[1-9][0-9]{0,2})$/.test(p) && Number(p) <= 255)
}

function ipv6(value) {
  if (value.includes(".")) {
    var tail = value.slice(value.lastIndexOf(":") + 1)
    if (!ipv4(tail)) return false
    value = value.slice(0, -tail.length) + "0:0"
  }
  var halves = value.split("::")
  if (halves.length > 2) return false
  var parts = []
  for (var half of halves)
    if (half) parts = parts.concat(half.split(":"))
  return (halves.length === 2 ? parts.length < 8 : parts.length === 8)
    && parts.every(p => /^[0-9a-f]{1,4}$/i.test(p))
}

function validToken(kind, value) {
  if (kind === "domain") {
    var name = value.replace(/^~/, "").replace(/\.$/, "")
    return name.length <= 253 && name.includes(".")
      && name.split(".").every(p => /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/i.test(p))
  }
  var parts = value.split("/")
  var v4 = ipv4(parts[0])
  if (!v4 && !ipv6(parts[0])) return false
  return kind === "dns" ? parts.length === 1 : parts.length === 2
    && /^[1-9][0-9]{0,2}$/.test(parts[1]) && Number(parts[1]) <= (v4 ? 32 : 128)
}

function traffic(bytes) {
  if (bytes === undefined || bytes === null) return "—"
  var units = ["B", "KiB", "MiB", "GiB", "TiB"]
  var i = 0
  while (bytes >= 1024 && i < units.length - 1) {
    bytes /= 1024
    i++
  }
  return Number(bytes).toLocaleString(Qt.locale(), "f", i ? 1 : 0) + " " + units[i]
}
