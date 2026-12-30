// Keeps the phone's screen on while the Dashboard is open.
// The proper way, navigator.wakeLock, exists on https only, and Galaxy in the truck is plain http. A playing video keeps the screen on
// too, but on an iPhone only one with sound, which would stop his music, or live video as in a call. So this plays a tiny silent live
// picture that the page makes itself; for an iPhone it goes through a call from the page to itself. Nothing leaves the phone.
const SIZE = 32, FRAME_MS = 500

export class KeepAwake {
  constructor({ page = document, browser = navigator, Peer = globalThis.RTCPeerConnection, every = (fn, ms) => setInterval(fn, ms), end = id => clearInterval(id) } = {}) {
    Object.assign(this, { page, browser, Peer, every, end })
    this.run = 0
    this.undo = []
  }
  // True if something holds the screen as far as the page can tell. It never throws: without it the phone's own setting decides.
  async start() {
    this.stop()
    const run = this.run
    try {
      if (this.browser.wakeLock) {
        const lock = await this.browser.wakeLock.request("screen")
        this.keep(run, () => lock.release().catch(() => {}))
        return run === this.run
      }
    } catch {}
    try {
      if (run !== this.run) return false
      const picture = this.picture(run), video = this.video(run)
      video.srcObject = /Apple/.test(this.browser.vendor) ? await this.call(run, picture) : picture
      if (run !== this.run) return false
      await video.play()
      return run === this.run
    } catch {
      if (run === this.run) this.stop()
      return false
    }
  }
  stop() {
    this.run++
    for (const undo of this.undo.splice(0).reverse()) try { undo() } catch {}
  }
  keep(run, undo) { if (run === this.run) this.undo.push(undo); else undo() }
  picture(run) {
    const canvas = this.page.createElement("canvas"), pen = canvas.getContext("2d")
    canvas.width = canvas.height = SIZE
    let even = false
    const paint = () => { even = !even; pen.fillStyle = even ? "#000" : "#010101"; pen.fillRect(0, 0, SIZE, SIZE) }
    paint()
    const timer = this.every(paint, FRAME_MS), stream = canvas.captureStream(1000 / FRAME_MS)
    this.keep(run, () => { this.end(timer); for (const track of stream.getTracks()) track.stop() })
    return stream
  }
  video(run) {
    const video = this.page.createElement("video")
    video.muted = video.playsInline = true
    video.disablePictureInPicture = video.disableRemotePlayback = true
    video.setAttribute("aria-hidden", "true")
    // It has to be within the screen to count.
    video.style.cssText = "position:fixed;left:0;bottom:0;width:8px;height:8px;opacity:.01;pointer-events:none"
    this.page.body.append(video)
    this.keep(run, () => { video.srcObject = null; video.remove() })
    return video
  }
  async call(run, picture) {
    const from = new this.Peer(), to = new this.Peer()
    this.keep(run, () => { from.close(); to.close() })
    from.onicecandidate = event => to.addIceCandidate(event.candidate).catch(() => {})
    to.onicecandidate = event => from.addIceCandidate(event.candidate).catch(() => {})
    const arrived = new Promise(resolve => { to.ontrack = event => resolve(event.streams[0]) })
    for (const track of picture.getTracks()) from.addTrack(track, picture)
    await from.setLocalDescription(await from.createOffer())
    await to.setRemoteDescription(from.localDescription)
    await to.setLocalDescription(await to.createAnswer())
    await from.setRemoteDescription(to.localDescription)
    return arrived
  }
}
