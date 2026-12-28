# YuNet face detector

`face_detection_yunet_2023mar.onnx` is the stock OpenCV Zoo export, copied
byte-for-byte. SHA-256:
`8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` (232,589 bytes).

Source: <https://github.com/opencv/opencv_zoo/blob/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx>

Licence: MIT, per the LICENSE file in that model directory — Copyright (c) 2020
Shiqi Yu. The surrounding opencv_zoo repository is Apache-2.0; the model itself
carries the narrower MIT notice, reproduced in `LICENSE-YuNet` beside it.

`immich_memories.photos.face_detector` runs it, for what Immich doesn't say: where the eyes are on
a photo, and where a head is on a video frame. Who somebody is comes from Immich only.
`scripts/build_fixture_library.py` uses the same file to pin the fixture library's faces to its
people.

`cv2.FaceDetectorYN` runs it. It replaced the Haar cascade because OpenCV 5
ships neither `cv2.CascadeClassifier` in the main wheel nor any XML in
`cv2.data.haarcascades`, and because the cascade invented faces in tree bark:
on the six face-free CC0 fixtures in `tests/e2e/fixtures/library` it reported
four, YuNet reports none.
