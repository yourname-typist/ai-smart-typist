// ============================================================
// Upload helper — Phase 20
// Client-side compression (2500px, 90%) + XHR progress
// ============================================================

/**
 * Compress an image client-side using browser canvas.
 * Settings: max 2500px width/height, 90% JPEG quality.
 * Skips files < 500 KB (already small).
 */
async function compressImage(file, maxWidth = 2500, maxHeight = 2500, quality = 0.90) {
    if (!file.type.startsWith("image/")) return file;
    if (file.size < 500 * 1024) return file;

    return new Promise((resolve) => {
        const img = new Image();
        const url = URL.createObjectURL(file);

        img.onload = () => {
            URL.revokeObjectURL(url);

            let { width, height } = img;

            if (width > maxWidth || height > maxHeight) {
                const ratio = Math.min(maxWidth / width, maxHeight / height);
                width = Math.round(width * ratio);
                height = Math.round(height * ratio);
            }

            const canvas = document.createElement("canvas");
            canvas.width = width;
            canvas.height = height;
            const ctx = canvas.getContext("2d");
            ctx.drawImage(img, 0, 0, width, height);

            canvas.toBlob((blob) => {
                if (!blob || blob.size >= file.size) {
                    resolve(file);
                    return;
                }

                const compressedFile = new File(
                    [blob],
                    file.name.replace(/\.[^.]+$/, ".jpg"),
                    { type: "image/jpeg", lastModified: Date.now() }
                );
                console.log(
                    `[COMPRESS] ${file.name}: ${(file.size / 1024).toFixed(0)}KB → ${(blob.size / 1024).toFixed(0)}KB ` +
                    `(${width}x${height})`
                );
                resolve(compressedFile);
            }, "image/jpeg", quality);
        };

        img.onerror = () => {
            URL.revokeObjectURL(url);
            resolve(file);
        };

        img.src = url;
    });
}

/**
 * Upload files — compresses images, sends to backend via XHR (for progress).
 * Supports single PDF OR multiple images.
 * Order preserved (Promise.all maintains array order).
 *
 * Progress callback: window.__uploadProgressCallback(percent, message)
 */
window.uploadDocument = async function (files, session) {
    const fileArr = Array.isArray(files) ? files : [files];

    if (window.__uploadProgressCallback) {
        window.__uploadProgressCallback(0, "Preparing files");
    }

    // Compress images in parallel (order preserved)
    const total = fileArr.length;
    let processed = 0;
    const compressedFiles = await Promise.all(
        fileArr.map(async (f) => {
            const c = await compressImage(f);
            processed++;
            if (window.__uploadProgressCallback) {
                const pct = Math.round((processed / total) * 25);  // 0-25%
                window.__uploadProgressCallback(pct, `Compressing ${processed}/${total}`);
            }
            return c;
        })
    );

    // Build form data
    const formData = new FormData();
    for (const f of compressedFiles) {
        formData.append("files", f);
    }

    // Upload via XHR for progress
    return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();

        xhr.upload.addEventListener("progress", (e) => {
            if (e.lengthComputable && window.__uploadProgressCallback) {
                const pct = 25 + Math.round((e.loaded / e.total) * 65);  // 25-90%
                window.__uploadProgressCallback(pct, "Uploading");
            }
        });

        xhr.addEventListener("load", () => {
            if (xhr.status >= 200 && xhr.status < 300) {
                try {
                    const data = JSON.parse(xhr.responseText);
                    if (window.__uploadProgressCallback) {
                        window.__uploadProgressCallback(95, "Processing response");
                    }
                    resolve(data);
                } catch (e) {
                    reject(new Error("Invalid response from server"));
                }
            } else {
                let detail = "Upload failed";
                try {
                    const err = JSON.parse(xhr.responseText);
                    detail = err.detail || detail;
                } catch (_) {}
                reject(new Error(detail));
            }
        });

        xhr.addEventListener("error", () => reject(new Error("Network error during upload")));
        xhr.addEventListener("abort", () => reject(new Error("Upload cancelled")));

        xhr.open("POST", window.APP_CONFIG.API_BASE_URL + "/api/upload");
        xhr.setRequestHeader("Authorization", "Bearer " + session.access_token);
        xhr.send(formData);
    });
};
