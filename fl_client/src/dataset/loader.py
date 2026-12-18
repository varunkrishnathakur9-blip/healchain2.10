import tensorflow as tf
from pathlib import Path
import json
import os
import numpy as np

LOCAL_DATA_DIR = Path(__file__).parent.parent.parent / "local_data"
CLASS_LABELS = {"NORMAL": 0, "PNEUMONIA": 1}
IMAGE_SUFFIXES = {".jpeg", ".jpg", ".png"}

def load_local_dataset(dataset_type: str = "chestxray"):
    """
    Load local dataset matching the task type.
    Tries real data first, falls back to structure dummy data.
    Returns a tf.data.Dataset object.
    """
    explicit_dataset_path = os.getenv("FL_LOCAL_DATASET_PATH", "").strip()
    if explicit_dataset_path:
        return load_dataset_directory(Path(explicit_dataset_path))
    return load_real_local_dataset(str(LOCAL_DATA_DIR), dataset_type)

def load_real_local_dataset(dataset_path: str, dataset_type: str):
    """
    Load REAL local dataset from disk.
    
    Expected structure:
    local_data/
    ├── chestxray/
    │   ├── images/
    │   │   ├── sample_0001.npy
    │   │   └── ...
    │   └── labels.json
    
    Returns:
        A tf.data.Dataset object.
    """
    data_dir = Path(dataset_path) / dataset_type
    return load_dataset_directory(data_dir)


def load_dataset_directory(data_dir: Path):
    """Load the existing .npy layout or a class-folder image partition.

    Both paths preserve the current pixel convention: resize to 224x224 RGB
    and expose raw float pixels in [0, 255]. No checkpoint-specific
    normalization is inferred here.
    """
    data_dir = Path(data_dir)
    if not data_dir.exists():
        raise FileNotFoundError(f"Dataset not found: {data_dir}")
    
    images_dir = data_dir / "images"
    labels_file = data_dir / "labels.json"
    if images_dir.is_dir() and labels_file.is_file():
        return _load_npy_dataset(data_dir, images_dir, labels_file)

    class_files = []
    class_counts = {name: 0 for name in CLASS_LABELS}
    for class_name, label in CLASS_LABELS.items():
        class_dir = data_dir / class_name
        if not class_dir.is_dir():
            continue
        for path in sorted(class_dir.rglob("*")):
            if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES:
                class_files.append((path, label))
                class_counts[class_name] += 1
    if not class_files:
        raise ValueError(
            f"No supported .npy images/labels.json or NORMAL/PNEUMONIA class folders found in {data_dir}"
        )
    if not class_counts["NORMAL"] or not class_counts["PNEUMONIA"]:
        raise ValueError("Class-folder dataset must contain both NORMAL and PNEUMONIA images")

    paths = [str(path) for path, _label in class_files]
    labels = [label for _path, label in class_files]

    def decode_and_resize(image_path, label):
        encoded = tf.io.read_file(image_path)
        image = tf.io.decode_image(encoded, channels=1, expand_animations=False)
        image = tf.ensure_shape(image, (None, None, 1))
        image = tf.image.grayscale_to_rgb(image)
        image = tf.image.resize(image, (224, 224))
        return image, tf.cast(label, tf.int64)

    dataset = tf.data.Dataset.from_tensor_slices((paths, labels))
    # Shuffle paths before decoding so the buffer stores filenames rather than
    # up to 1000 decoded 224x224x3 float tensors.
    dataset = dataset.shuffle(buffer_size=min(1000, len(class_files)))
    dataset = dataset.map(decode_and_resize, num_parallel_calls=1)
    dataset = dataset.batch(16).prefetch(1)
    print(
        f"[Dataset] Loaded class-folder partition: {len(class_files)} samples "
        f"(NORMAL={class_counts['NORMAL']}, PNEUMONIA={class_counts['PNEUMONIA']}); "
        "pixels remain in [0, 255]"
    )
    return dataset


def _load_npy_dataset(data_dir: Path, images_dir: Path, labels_file: Path):
    # Load images
    image_files = sorted(list(images_dir.glob("*.npy")))
    if not image_files:
        raise ValueError(f"No image files found in {images_dir}")

    # Load labels
    with open(labels_file) as f:
        labels_dict = json.load(f)

    first = True
    def generator():
        for img_file in image_files:
            img = np.load(img_file).astype(np.float32)
            # Transpose if channel-first (1, 64, 64) to channel-last (64, 64, 1)
            if img.shape == (1, 64, 64):
                img = np.transpose(img, (1, 2, 0))
            # If model expects 3 channels, convert grayscale to RGB
            if img.shape == (64, 64, 1):
                img = np.repeat(img, 3, axis=-1)  # (64, 64, 3)
            # Resize to (224, 224, 3)
            img = tf.image.resize(img, (224, 224)).numpy()
            label = labels_dict.get(img_file.stem)
            nonlocal first
            if first:
                print(f"[DEBUG] Yielding image shape: {img.shape}, label: {label}")
                first = False
            yield img, label

    output_signature = (
        tf.TensorSpec(shape=(224, 224, 3), dtype=tf.float32),
        tf.TensorSpec(shape=(), dtype=tf.int64)
    )

    dataset = tf.data.Dataset.from_generator(generator, output_signature=output_signature)
    dataset = dataset.shuffle(buffer_size=min(1000, len(image_files))).batch(16).prefetch(tf.data.AUTOTUNE)
    print(f"[Dataset] Using generator for {len(image_files)} samples from {data_dir.name}")
    return dataset
