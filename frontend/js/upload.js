// ============================================================
// Upload helper — Phase 21
// Compression + XHR progress + session_id support
// ============================================================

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
            canvas.getContext("2d").drawImage(img, 0, 0, width, height);

            canvas.toBlob((blob) => {
                if (!blob || blob.size >= file.size) { resolve(file); return; }
                resolve(new File(
                    [blob],
                    file.name.replace(/\.[^.]+$/, ".jpg"),
                    { type: "image/jpeg", lastModified: Date.now() }
                ));
            }, "image/jpeg", quality);
        };
        img.onerror = () => { URL.revokeObjectURL(url); resolve(file); };
        img.src = url;
    });
}

window.uploadDocument = async function (files, session, sessionId = null) {
    const fileArr = Array.isArray(files) ? files : [files];

    if (window.__uploadProgressCallback) window.__uploadProgressCallback(0, "Preparing files");

    const total = fileArr.length;
    let processed = 0;
    const compressedFiles = await Promise.all(
        fileArr.map(async (f) => {
            const c = await compressImage(f);
            processed++;
            if (window.__uploadProgressCallback) {
                const pct = Math.round((processed / total) * 25);
                window.__uploadProgressCallback(pct, `Compressing ${processed}/${total}`);
            }
            return c;
        })
    );

    const formData = new FormData();
    for (const f of compressedFiles) formData.append("files", f);
    if (sessionId) formData.append("session_id", sessionId);

    return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();

        xhr.upload.addEventListener("progress", (e) => {
            if (e.lengthComputable && window.__uploadProgressCallback) {
                const pct = 25 + Math.round((e.loaded / e.total) * 65);
                window.__uploadProgressCallback(pct, "Uploading");
            }
        });

        xhr.addEventListener("load", () => {
            if (xhr.status >= 200 && xhr.status < 300) {
                try {
                    const data = JSON.parse(xhr.responseText);
                    if (window.__uploadProgressCallback) window.__uploadProgressCallback(95, "Processing response");
                    resolve(data);
                } catch (e) { reject(new Error("Invalid response")); }
            } else {
                let detail = "Upload failed";
                try { detail = JSON.parse(xhr.responseText).detail || detail; } catch (_) {}
                reject(new Error(detail));
            }
        });
        xhr.addEventListener("error", () => reject(new Error("Network error")));
        xhr.addEventListener("abort", () => reject(new Error("Upload cancelled")));

        xhr.open("POST", window.APP_CONFIG.API_BASE_URL + "/api/upload");
        xhr.setRequestHeader("Authorization", "Bearer " + session.access_token);
        xhr.send(formData);
    });
};
