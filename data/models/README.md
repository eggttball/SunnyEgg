# 本機人臉與智慧影片辨識模型

所有模型皆於本機離線執行，程式不會在背景上傳任何照片或影片。

## 舊版／照片人臉辨識（OpenCV Zoo）
- `face_detection_yunet_2023mar.onnx`
  https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet
- `face_recognition_sface_2021dec.onnx`
  https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface

下載模型的原始 ONNX 檔放進此資料夾，並保留官方模型授權資訊。
YuNet 偵測人臉位置；SFace 計算本機特徵。幼兒辨識效果需用實際素材校準。

## 智慧影片辨識（GPU 追蹤 ＋ 雙向人臉 ＋ 衣著 Re-ID）
使用 `--video-engine smart`（預設）時，需安裝 `requirements-smart-video.txt` 並將模型預載至本目錄：
- `yolo11s.pt`：Ultralytics YOLO11s 人體偵測與 BoT-SORT 追蹤模型
- `insightface/models/buffalo_l/`：InsightFace RetinaFace + ArcFace (`w600k_r50`) 人臉辨識模型
- `torch/`：PyTorch `convnext_tiny`（ImageNet 預訓練權重，供同支影片衣著特徵 Re-ID 使用）
