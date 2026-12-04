/* ClipForge — POST /api/blob-upload
   Vercel Blob client-upload endpoint. The browser uploads the source
   video DIRECTLY to Vercel Blob (files never pass through this
   function); this endpoint only issues the short-lived client token
   via @vercel/blob/client `handleUpload`, and receives the
   upload-completed callback.

   The read-write token lives ONLY in the Vercel server-side env var
   BLOB_READ_WRITE_TOKEN (auto-set when a Blob store is connected to
   the project) — it is never sent to the browser. Without it this
   endpoint returns a clear `blob_not_configured` error. */
"use strict";

import { handleUpload } from "@vercel/blob/client";

const MAX_SIZE_BYTES = 500 * 1024 * 1024; // 500 MB upload cap

function send(res, code, obj) {
  res.statusCode = code;
  res.setHeader("Content-Type", "application/json");
  res.end(JSON.stringify(obj));
}

export default async function handler(req, res) {
  if (req.method !== "POST") return send(res, 405, { error: "method_not_allowed" });
  if (!process.env.BLOB_READ_WRITE_TOKEN) {
    return send(res, 500, {
      error: "blob_not_configured",
      message: "Uploads are not configured: the site owner needs to connect a Vercel Blob store to this project (Vercel → Storage → Blob), which sets BLOB_READ_WRITE_TOKEN, then redeploy. See README setup.",
    });
  }
  let body = req.body;
  if (typeof body === "string") { try { body = JSON.parse(body); } catch { body = null; } }
  if (!body || typeof body !== "object") {
    return send(res, 400, { error: "invalid_body", message: "Expected a JSON upload request body." });
  }
  try {
    const jsonResponse = await handleUpload({
      body,
      request: req,
      onBeforeGenerateToken: async () => ({
        // Only video files, up to 500 MB. The token payload is a static
        // purpose marker — nothing sensitive is embedded in it.
        allowedContentTypes: ["video/*"],
        maximumSizeInBytes: MAX_SIZE_BYTES,
        addRandomSuffix: true,
        tokenPayload: JSON.stringify({ app: "clipforge", purpose: "source-upload" }),
      }),
      onUploadCompleted: async ({ blob }) => {
        // No-op by design: the browser passes blob.url to /api/trigger
        // itself, so there is nothing to persist here.
        console.log("blob upload completed:", blob.pathname, blob.url);
      },
    });
    return send(res, 200, jsonResponse);
  } catch (e) {
    console.error("blob upload error", e);
    return send(res, 400, {
      error: "blob_upload_failed",
      message: (e && e.message) || "Could not authorise the upload.",
    });
  }
}
