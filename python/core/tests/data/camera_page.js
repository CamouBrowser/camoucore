// What each launcher's real-browser camera tests run in a page (test_page_camera_browser.py
// and page-camera-browser.test.ts): window.cam opens the camera and says what it shows.
window.cam = {
  async open(video = { width: 1280, height: 720 }) {
    const stream = await navigator.mediaDevices.getUserMedia({ video });
    this.track = stream.getVideoTracks()[0];
    this.ended = false;
    this.track.onended = () => { this.ended = true; };
    this.video = document.createElement("video");
    this.video.muted = true;
    this.video.srcObject = stream;
    // Where a test takes its screenshot.
    this.video.style = "position: fixed; top: 0; left: 0";
    document.body.append(this.video);
    await this.video.play();
    this.times = [];
    const onFrame = (_, meta) => {
      this.times.push([meta.presentationTime / 1000, meta.presentedFrames]);
      this.video.requestVideoFrameCallback(onFrame);
    };
    this.video.requestVideoFrameCallback(onFrame);
    return { label: this.track.label, state: this.track.readyState };
  },
  // The size of the picture, and the pace of the frames so far: the median, which a
  // few frames a busy machine presents late do not move, and the longest pause.
  sample() {
    const { videoWidth: width, videoHeight: height } = this.video;
    const gaps = this.times.slice(1).map(([at, n], i) => (at - this.times[i][0]) / (n - this.times[i][1]));
    const pauses = this.times.slice(1).map(([at], i) => at - this.times[i][0]);
    gaps.sort((a, b) => a - b);
    return {
      size: [width, height], state: this.track.readyState, frames: this.times.length,
      fps: 1 / gaps[gaps.length >> 1], pause: Math.max(...pauses),
    };
  },
  // "given", the error's name, or "asks" when the request waits at the prompt.
  ask() {
    const asked = navigator.mediaDevices.getUserMedia({ video: true }).then((stream) => {
      for (const track of stream.getTracks()) track.stop();
      return "given";
    }, (error) => error.name);
    return Promise.race([asked, new Promise((resolve) => setTimeout(resolve, 1000, "asks"))]);
  },
};
