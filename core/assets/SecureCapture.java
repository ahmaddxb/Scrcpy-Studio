import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.hardware.HardwareBuffer;
import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaFormat;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.Binder;
import android.os.IBinder;
import android.os.Parcel;
import android.os.Parcelable;
import android.os.SystemClock;
import android.util.Base64;
import android.view.InputDevice;
import android.view.InputEvent;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.Surface;

import java.io.BufferedOutputStream;
import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.DataOutputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.lang.reflect.Constructor;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.nio.ByteBuffer;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Lightweight app_process helper for capturing FLAG_SECURE displays via ADB shell privileges.
 *
 * Modes:
 *   stream <displayId> [maxWidth] [quality] [targetFps]
 *     Writes length-prefixed JPEG frames to stdout:
 *       magic "SV01" (4 bytes) | origW (int32 BE) | origH (int32 BE) | len (int32 BE) | jpeg[len]
 *
 *   single <displayId> <outPath> [maxWidth] [quality]
 *     Saves a single JPEG screenshot to outPath and prints status to stdout.
 */
public class SecureCapture {
    private static final String INTERNAL_CLASS = "android.window.ScreenCaptureInternal";
    private static final String PARAMS_CLASS = "android.window.ScreenCapture$ScreenCaptureParams";
    private static final String CALLBACK_DESC = "android.window.IScreenCaptureCallback";
    private static final byte[] MAGIC = new byte[]{'S', 'V', '0', '1'};
    private static final byte[] H264_MAGIC = new byte[]{'S', 'V', 'H', '1'};

    private static Object cachedWm = null;
    private static Method cachedScreenCaptureMethod = null;
    private static Class<?> cachedCallbackInterface = null;
    private static Class<?> cachedResultClass = null;
    private static Parcelable.Creator<?> cachedResultCreator = null;
    private static int cachedPath = 0; // 1 = IWindowManager.screenCapture, 2 = ScreenCaptureInternal, 3 = legacy

    public static void main(String[] args) {
        try {
            exemptHiddenApis();
            String mode = (args.length >= 1) ? args[0] : "stream";

            if ("stream".equals(mode)) {
                int displayId = (args.length >= 2) ? Integer.parseInt(args[1]) : 0;
                int maxWidth = (args.length >= 3) ? Integer.parseInt(args[2]) : 720;
                int quality = (args.length >= 4) ? Integer.parseInt(args[3]) : 72;
                int targetFps = (args.length >= 5) ? Integer.parseInt(args[4]) : 12;
                runStream(displayId, maxWidth, quality, targetFps);
            } else if ("h264".equals(mode)) {
                int displayId = (args.length >= 2) ? Integer.parseInt(args[1]) : 0;
                int maxWidth = (args.length >= 3) ? Integer.parseInt(args[2]) : 720;
                int bitrateMbps = (args.length >= 4) ? Integer.parseInt(args[3]) : 6;
                int targetFps = (args.length >= 5) ? Integer.parseInt(args[4]) : 30;
                runH264Stream(displayId, maxWidth, bitrateMbps, targetFps);
            } else if ("single".equals(mode)) {
                int displayId = (args.length >= 2) ? Integer.parseInt(args[1]) : 0;
                String outPath = (args.length >= 3) ? args[2] : "/data/local/tmp/secure_test.jpg";
                int maxWidth = (args.length >= 4) ? Integer.parseInt(args[3]) : 720;
                int quality = (args.length >= 5) ? Integer.parseInt(args[4]) : 85;
                runSingle(displayId, outPath, maxWidth, quality);
            } else if ("bench".equals(mode)) {
                int displayId = (args.length >= 2) ? Integer.parseInt(args[1]) : 0;
                int maxWidth = (args.length >= 3) ? Integer.parseInt(args[2]) : 720;
                int quality = (args.length >= 4) ? Integer.parseInt(args[3]) : 74;
                int frames = (args.length >= 5) ? Integer.parseInt(args[4]) : 10;
                runBench(displayId, maxWidth, quality, frames);
            } else {
                // Backwards-compatible positional single capture: <displayId> <outPath> [maxWidth] [quality]
                int displayId = Integer.parseInt(mode);
                String outPath = (args.length >= 2) ? args[1] : "/data/local/tmp/secure_test.jpg";
                int maxWidth = (args.length >= 3) ? Integer.parseInt(args[2]) : 720;
                int quality = (args.length >= 4) ? Integer.parseInt(args[3]) : 85;
                runSingle(displayId, outPath, maxWidth, quality);
            }
            System.exit(0);
        } catch (Throwable t) {
            System.err.println("FAIL: " + t.getClass().getName() + ": " + t.getMessage());
            t.printStackTrace(System.err);
            System.exit(1);
        }
    }

    private static void runBench(int displayId, int maxWidth, int quality, int frames) throws Exception {
        // Warmup
        Bitmap warm = capture(displayId);
        warm.recycle();

        long sumCap = 0, sumScale = 0, sumJpg = 0, sumBytes = 0;
        long sumHwCap = 0;
        ByteArrayOutputStream baos = new ByteArrayOutputStream(128 * 1024);
        long tAll = System.currentTimeMillis();
        for (int i = 0; i < frames; i++) {
            long t0 = System.currentTimeMillis();
            Bitmap bmp = capture(displayId);
            long t1 = System.currentTimeMillis();
            Bitmap outBmp = scaleIfNeeded(bmp, maxWidth);
            long t2 = System.currentTimeMillis();
            baos.reset();
            outBmp.compress(Bitmap.CompressFormat.JPEG, quality, baos);
            long t3 = System.currentTimeMillis();
            sumCap += (t1 - t0);
            sumScale += (t2 - t1);
            sumJpg += (t3 - t2);
            sumBytes += baos.size();
            outBmp.recycle();
        }
        long dtAll = System.currentTimeMillis() - tAll;
        System.out.println("BENCH_COPY frames=" + frames
                + " avg_cap_copy_ms=" + (sumCap / frames)
                + " avg_scale_ms=" + (sumScale / frames)
                + " avg_jpeg_ms=" + (sumJpg / frames)
                + " avg_kb=" + (sumBytes / frames / 1024)
                + " total_ms=" + dtAll
                + " est_fps=" + String.format("%.1f", (frames * 1000.0) / Math.max(1, dtAll)));

        // Now measure raw HardwareBuffer delivery time WITHOUT Bitmap.copy()
        long tHwStart = System.currentTimeMillis();
        for (int i = 0; i < frames; i++) {
            long t0 = System.currentTimeMillis();
            HardwareBuffer hb = captureHardwareBuffer(displayId);
            long t1 = System.currentTimeMillis();
            sumHwCap += (t1 - t0);
            hb.close();
        }
        long dtHw = System.currentTimeMillis() - tHwStart;
        System.out.println("BENCH_RAW_HB frames=" + frames
                + " avg_hb_ms=" + (sumHwCap / frames)
                + " total_ms=" + dtHw
                + " ceiling_fps=" + String.format("%.1f", (frames * 1000.0) / Math.max(1, dtHw)));
    }

    private static HardwareBuffer captureHardwareBuffer(int displayId) throws Exception {
        if (cachedWm == null) cachedWm = getWindowManager();
        if (cachedScreenCaptureMethod == null) {
            cachedScreenCaptureMethod = findMethod(cachedWm.getClass(), "screenCapture", 2);
        }
        Object params = buildParams(displayId);
        final CountDownLatch latch = new CountDownLatch(1);
        final AtomicBoolean done = new AtomicBoolean(false);
        final AtomicReference<Object> resultRef = new AtomicReference<>();
        final Binder callbackBinder = new Binder() {
            { attachInterface(null, CALLBACK_DESC); }
            @Override
            protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) throws android.os.RemoteException {
                if (code == 1 || code == 2) {
                    int start = data.dataPosition();
                    try { data.enforceInterface(CALLBACK_DESC); } catch (Throwable ignored) { data.setDataPosition(start); }
                    try {
                        if (code == 1) {
                            Object res = readScreenCaptureResult(data);
                            if (done.compareAndSet(false, true)) { resultRef.set(res); latch.countDown(); }
                            else closeResultQuietly(res);
                        } else {
                            if (done.compareAndSet(false, true)) latch.countDown();
                        }
                    } catch (Throwable t) {
                        if (done.compareAndSet(false, true)) latch.countDown();
                    }
                    return true;
                }
                return super.onTransact(code, data, reply, flags);
            }
        };
        if (cachedCallbackInterface == null) cachedCallbackInterface = Class.forName(CALLBACK_DESC);
        Object cbProxy = Proxy.newProxyInstance(cachedCallbackInterface.getClassLoader(),
                new Class<?>[]{cachedCallbackInterface}, (p, m, a) -> "asBinder".equals(m.getName()) ? callbackBinder : null);
        cachedScreenCaptureMethod.invoke(cachedWm, params, cbProxy);
        if (!latch.await(5, TimeUnit.SECONDS)) throw new IllegalStateException("timeout");
        Object outcome = resultRef.get();
        if (outcome == null) throw new IllegalStateException("null result");
        return (HardwareBuffer) outcome.getClass().getMethod("getHardwareBuffer").invoke(outcome);
    }

    private static void runSingle(int displayId, String outPath, int maxWidth, int quality) throws Exception {
        long t0 = System.currentTimeMillis();
        Bitmap bmp = capture(displayId);
        int origW = bmp.getWidth();
        int origH = bmp.getHeight();
        Bitmap outBmp = scaleIfNeeded(bmp, maxWidth);

        ByteArrayOutputStream baos = new ByteArrayOutputStream(64 * 1024);
        if (!outBmp.compress(Bitmap.CompressFormat.JPEG, quality, baos)) {
            throw new IllegalStateException("JPEG compress returned false");
        }
        byte[] jpeg = baos.toByteArray();
        try (FileOutputStream fos = new FileOutputStream(outPath)) {
            fos.write(jpeg);
        }
        long dt = System.currentTimeMillis() - t0;
        System.out.println("OK orig=" + origW + "x" + origH
                + " out=" + outBmp.getWidth() + "x" + outBmp.getHeight()
                + " bytes=" + jpeg.length
                + " ms=" + dt
                + " path=" + outPath);
        outBmp.recycle();
    }

    private static void runH264Stream(int displayId, int maxWidth, int bitrateMbps, int targetFps) throws Exception {
        // Probe initial frame dimensions using zero-copy HardwareBuffer path
        HardwareBuffer initHb = captureHardwareBuffer(displayId);
        int initW = initHb.getWidth();
        int initH = initHb.getHeight();
        initHb.close();

        int encW = initW;
        int encH = initH;
        if (maxWidth > 0 && encW > maxWidth) {
            encH = Math.max(16, (int) Math.round((double) encH * maxWidth / encW));
            encW = maxWidth;
        }
        // Align to even dimensions (multiple of 2; round to 16 for broad HW encoder support)
        encW = Math.max(16, (encW + 8) & ~15);
        encH = Math.max(16, (encH + 8) & ~15);

        final int fps = Math.max(5, Math.min(60, targetFps));
        final int bitrate = Math.max(1, Math.min(24, bitrateMbps)) * 1_000_000;

        MediaFormat format = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, encW, encH);
        format.setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface);
        format.setInteger(MediaFormat.KEY_BIT_RATE, bitrate);
        format.setInteger(MediaFormat.KEY_FRAME_RATE, fps);
        format.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1);
        format.setInteger(MediaFormat.KEY_BITRATE_MODE, MediaCodecInfo.EncoderCapabilities.BITRATE_MODE_VBR);
        try {
            format.setInteger(MediaFormat.KEY_MAX_B_FRAMES, 0);
            format.setInteger(MediaFormat.KEY_PRIORITY, 0);
        } catch (Throwable ignored) {}

        final MediaCodec codec = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_VIDEO_AVC);
        codec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
        final Surface inputSurface = codec.createInputSurface();
        codec.start();

        final AtomicBoolean running = new AtomicBoolean(true);
        final AtomicBoolean pipeFailed = new AtomicBoolean(false);
        final AtomicInteger currentOrigW = new AtomicInteger(initW);
        final AtomicInteger currentOrigH = new AtomicInteger(initH);
        final DataOutputStream out = new DataOutputStream(new BufferedOutputStream(System.out, 256 * 1024));
        startInputListener(displayId, running);

        Thread drainThread = new Thread(() -> {
            MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
            byte[] packetBuf = new byte[128 * 1024];
            try {
                while (running.get() || !pipeFailed.get()) {
                    int idx = codec.dequeueOutputBuffer(info, 25_000);
                    if (idx >= 0) {
                        try {
                            ByteBuffer encoded = codec.getOutputBuffer(idx);
                            if (encoded != null && info.size > 0) {
                                int flags = 0;
                                if ((info.flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG) != 0) flags |= 1;
                                if ((info.flags & MediaCodec.BUFFER_FLAG_KEY_FRAME) != 0) flags |= 2;

                                if (info.size > packetBuf.length) {
                                    packetBuf = new byte[info.size];
                                }
                                encoded.position(info.offset);
                                encoded.limit(info.offset + info.size);
                                encoded.get(packetBuf, 0, info.size);

                                out.write(H264_MAGIC);
                                out.writeInt(currentOrigW.get());
                                out.writeInt(currentOrigH.get());
                                out.writeInt(flags);
                                out.writeInt(info.size);
                                out.write(packetBuf, 0, info.size);
                                out.flush();
                            }
                        } finally {
                            codec.releaseOutputBuffer(idx, false);
                        }
                        if ((info.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0) break;
                    } else if (idx == MediaCodec.INFO_TRY_AGAIN_LATER && !running.get()) {
                        break;
                    }
                }
            } catch (IOException ioe) {
                pipeFailed.set(true);
                running.set(false);
            } catch (Throwable t) {
                System.err.println("H264 drain error: " + t.getMessage());
                running.set(false);
            }
        }, "sv-h264-drain");
        drainThread.setDaemon(true);
        drainThread.start();

        final long minFrameMs = Math.max(8L, 1000L / fps);
        final Rect dstRect = new Rect(0, 0, encW, encH);
        final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG);
        boolean useHardwareCanvas = true;
        int consecutiveErrors = 0;

        try {
            while (running.get() && !pipeFailed.get()) {
                long frameStart = System.currentTimeMillis();
                HardwareBuffer hb = null;
                Bitmap wrapped = null;
                Bitmap swCopy = null;
                try {
                    hb = captureHardwareBuffer(displayId);
                    currentOrigW.set(hb.getWidth());
                    currentOrigH.set(hb.getHeight());
                    wrapped = Bitmap.wrapHardwareBuffer(hb, null);
                    if (wrapped == null) {
                        throw new IllegalStateException("wrapHardwareBuffer returned null");
                    }

                    Canvas canvas = null;
                    if (useHardwareCanvas) {
                        try {
                            canvas = inputSurface.lockHardwareCanvas();
                        } catch (Throwable hwErr) {
                            System.err.println("lockHardwareCanvas unavailable, falling back to software canvas: " + hwErr.getMessage());
                            useHardwareCanvas = false;
                        }
                    }
                    if (canvas != null) {
                        try {
                            canvas.drawBitmap(wrapped, null, dstRect, paint);
                        } finally {
                            inputSurface.unlockCanvasAndPost(canvas);
                        }
                    } else {
                        swCopy = wrapped.copy(Bitmap.Config.ARGB_8888, false);
                        Canvas swCanvas = inputSurface.lockCanvas(null);
                        try {
                            swCanvas.drawBitmap(swCopy, null, dstRect, paint);
                        } finally {
                            inputSurface.unlockCanvasAndPost(swCanvas);
                        }
                    }
                    consecutiveErrors = 0;
                } catch (Throwable t) {
                    if (!running.get() || pipeFailed.get()) break;
                    consecutiveErrors++;
                    System.err.println("H264 frame error (" + consecutiveErrors + "): " + t.getMessage());
                    if (consecutiveErrors >= 10) break;
                    try {
                        Thread.sleep(100L);
                    } catch (InterruptedException ie) {
                        break;
                    }
                } finally {
                    if (swCopy != null && !swCopy.isRecycled()) swCopy.recycle();
                    if (wrapped != null && !wrapped.isRecycled()) wrapped.recycle();
                    if (hb != null) hb.close();
                }

                long elapsed = System.currentTimeMillis() - frameStart;
                long sleepMs = minFrameMs - elapsed;
                if (sleepMs > 1) {
                    try {
                        Thread.sleep(sleepMs);
                    } catch (InterruptedException ie) {
                        break;
                    }
                }
            }
        } finally {
            running.set(false);
            try { codec.signalEndOfInputStream(); } catch (Throwable ignored) {}
            try { drainThread.join(1000L); } catch (InterruptedException ignored) {}
            try { codec.stop(); } catch (Throwable ignored) {}
            try { codec.release(); } catch (Throwable ignored) {}
            try { inputSurface.release(); } catch (Throwable ignored) {}
        }
    }

    private static void runStream(int displayId, int maxWidth, int quality, int targetFps) throws Exception {
        long minFrameMs = (targetFps > 0) ? Math.max(20L, 1000L / targetFps) : 80L;
        OutputStream rawOut = new BufferedOutputStream(System.out, 256 * 1024);
        DataOutputStream out = new DataOutputStream(rawOut);
        ByteArrayOutputStream baos = new ByteArrayOutputStream(128 * 1024);
        int consecutiveErrors = 0;
        AtomicBoolean streamRunning = new AtomicBoolean(true);
        startInputListener(displayId, streamRunning);

        while (streamRunning.get()) {
            long frameStart = System.currentTimeMillis();
            Bitmap bmp = null;
            Bitmap outBmp = null;
            try {
                bmp = capture(displayId);
                int origW = bmp.getWidth();
                int origH = bmp.getHeight();
                outBmp = scaleIfNeeded(bmp, maxWidth);
                bmp = null; // recycled or aliased by outBmp

                baos.reset();
                if (!outBmp.compress(Bitmap.CompressFormat.JPEG, quality, baos)) {
                    throw new IllegalStateException("JPEG compress returned false");
                }
                int len = baos.size();
                out.write(MAGIC);
                out.writeInt(origW);
                out.writeInt(origH);
                out.writeInt(len);
                baos.writeTo(out);
                out.flush();
                consecutiveErrors = 0;
            } catch (java.io.IOException ioe) {
                // Pipe closed by PC client — exit cleanly
                break;
            } catch (Throwable t) {
                consecutiveErrors++;
                System.err.println("Frame error (" + consecutiveErrors + "): " + t.getMessage());
                if (consecutiveErrors >= 10) {
                    throw new IllegalStateException("Too many consecutive capture errors: " + t.getMessage(), t);
                }
                try {
                    Thread.sleep(250L);
                } catch (InterruptedException ie) {
                    break;
                }
            } finally {
                if (outBmp != null && !outBmp.isRecycled()) outBmp.recycle();
                if (bmp != null && !bmp.isRecycled()) bmp.recycle();
            }

            long elapsed = System.currentTimeMillis() - frameStart;
            long sleepMs = minFrameMs - elapsed;
            if (sleepMs > 2) {
                try {
                    Thread.sleep(sleepMs);
                } catch (InterruptedException ie) {
                    break;
                }
            }
        }
    }

    private static Bitmap scaleIfNeeded(Bitmap bmp, int maxWidth) {
        if (maxWidth > 0 && bmp.getWidth() > maxWidth) {
            int newH = Math.max(1, (int) Math.round((double) bmp.getHeight() * maxWidth / bmp.getWidth()));
            Bitmap scaled = Bitmap.createScaledBitmap(bmp, maxWidth, newH, true);
            if (scaled != bmp) {
                bmp.recycle();
            }
            return scaled;
        }
        return bmp;
    }

    private static void exemptHiddenApis() {
        try {
            Class<?> vmRuntime = Class.forName("dalvik.system.VMRuntime");
            Object runtime = vmRuntime.getDeclaredMethod("getRuntime").invoke(null);
            vmRuntime.getDeclaredMethod("setHiddenApiExemptions", String[].class)
                    .invoke(runtime, (Object) new String[]{"Landroid/window/", "Landroid/view/", "Landroid/os/"});
        } catch (Throwable t) {
            System.err.println("WARN hiddenApiExemptions: " + t);
        }
    }

    private static Bitmap capture(int displayId) throws Exception {
        if (cachedWm == null) {
            cachedWm = getWindowManager();
        }

        if (cachedPath == 1) {
            return captureWithCallback(cachedWm, cachedScreenCaptureMethod, buildParams(displayId));
        } else if (cachedPath == 2) {
            return captureWithInternalApi(cachedWm, displayId);
        } else if (cachedPath == 3) {
            return captureLegacy(cachedWm, displayId);
        }

        // First call: auto-detect working API path
        try {
            Object params = buildParams(displayId);
            Method m = findMethod(cachedWm.getClass(), "screenCapture", 2);
            if (m != null) {
                Bitmap b = captureWithCallback(cachedWm, m, params);
                cachedScreenCaptureMethod = m;
                cachedPath = 1;
                return b;
            }
        } catch (Throwable t) {
            System.err.println("Path 1 (screenCapture) unavailable: " + t.getMessage());
        }

        try {
            Class.forName(INTERNAL_CLASS);
            Bitmap b = captureWithInternalApi(cachedWm, displayId);
            cachedPath = 2;
            return b;
        } catch (Throwable t) {
            System.err.println("Path 2 (ScreenCaptureInternal) unavailable: " + t.getMessage());
        }

        Bitmap b = captureLegacy(cachedWm, displayId);
        cachedPath = 3;
        return b;
    }

    private static Object getWindowManager() throws Exception {
        IBinder binder = (IBinder) Class.forName("android.os.ServiceManager")
                .getMethod("getService", String.class)
                .invoke(null, "window");
        if (binder == null) throw new IllegalStateException("window service is null");
        return Class.forName("android.view.IWindowManager$Stub")
                .getMethod("asInterface", IBinder.class)
                .invoke(null, binder);
    }

    private static Method findMethod(Class<?> cls, String name, int paramCount) {
        for (Method m : cls.getMethods()) {
            if (m.getName().equals(name) && m.getParameterCount() == paramCount) return m;
        }
        return null;
    }

    private static Object buildParams(int displayId) throws Exception {
        Class<?> paramsClass = Class.forName(PARAMS_CLASS);
        Constructor<?> ctor = paramsClass.getDeclaredConstructor(
                int.class, int.class, int.class, int.class, int.class,
                boolean.class, boolean.class, boolean.class
        );
        ctor.setAccessible(true);
        return ctor.newInstance(
                displayId,
                1, // SECURE_CONTENT_POLICY_CAPTURE
                PixelFormat.RGBA_8888,
                0, // CAPTURE_MODE_NONE
                1, // PROTECTED_CONTENT_POLICY_CAPTURE
                false,
                true,
                true
        );
    }

    private static Bitmap captureWithCallback(Object wm, Method screenCaptureMethod, Object params) throws Exception {
        final CountDownLatch latch = new CountDownLatch(1);
        final AtomicBoolean done = new AtomicBoolean(false);
        final AtomicReference<Object> resultRef = new AtomicReference<>();
        final AtomicReference<Integer> failureRef = new AtomicReference<>(0);

        final Binder callbackBinder = new Binder() {
            {
                attachInterface(null, CALLBACK_DESC);
            }

            @Override
            protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) throws android.os.RemoteException {
                if (code == 1 || code == 2) {
                    int start = data.dataPosition();
                    try {
                        data.enforceInterface(CALLBACK_DESC);
                    } catch (Throwable ignored) {
                        data.setDataPosition(start);
                    }
                    try {
                        if (code == 1) {
                            Object res = readScreenCaptureResult(data);
                            if (done.compareAndSet(false, true)) {
                                resultRef.set(res);
                                latch.countDown();
                            } else {
                                closeResultQuietly(res);
                            }
                        } else {
                            int err = data.readInt();
                            if (done.compareAndSet(false, true)) {
                                failureRef.set(err);
                                latch.countDown();
                            }
                        }
                    } catch (Throwable t) {
                        if (done.compareAndSet(false, true)) {
                            failureRef.set(-1);
                            latch.countDown();
                        }
                    }
                    return true;
                }
                return super.onTransact(code, data, reply, flags);
            }
        };

        if (cachedCallbackInterface == null) {
            cachedCallbackInterface = Class.forName(CALLBACK_DESC);
        }
        Object cbProxy = Proxy.newProxyInstance(
                cachedCallbackInterface.getClassLoader(),
                new Class<?>[]{cachedCallbackInterface},
                new InvocationHandler() {
                    @Override
                    public Object invoke(Object proxy, Method method, Object[] args) {
                        if ("asBinder".equals(method.getName())) return callbackBinder;
                        return null;
                    }
                }
        );

        screenCaptureMethod.invoke(wm, params, cbProxy);

        if (!latch.await(5, TimeUnit.SECONDS)) {
            throw new IllegalStateException("Timed out waiting for screenCapture callback (5s)");
        }
        Object outcome = resultRef.get();
        if (outcome == null) {
            throw new IllegalStateException("screenCapture failed with code=" + failureRef.get());
        }
        HardwareBuffer hb = (HardwareBuffer) outcome.getClass().getMethod("getHardwareBuffer").invoke(outcome);
        if (hb == null) {
            throw new IllegalStateException("HardwareBuffer is null");
        }
        return hardwareBufferToBitmap(hb);
    }

    private static Object readScreenCaptureResult(Parcel data) throws Exception {
        if (cachedResultClass == null) {
            cachedResultClass = Class.forName("android.window.ScreenCapture$ScreenCaptureResult");
            try {
                cachedResultCreator = (Parcelable.Creator<?>) cachedResultClass.getField("CREATOR").get(null);
            } catch (Throwable ignored) {}
        }
        int start = data.dataPosition();
        if (cachedResultCreator != null) {
            try {
                Object typed = Parcel.class.getMethod("readTypedObject", Parcelable.Creator.class)
                        .invoke(data, cachedResultCreator);
                if (typed != null) return typed;
            } catch (Throwable ignored) {}
        }
        data.setDataPosition(start);
        return data.readParcelable(cachedResultClass.getClassLoader(), cachedResultClass);
    }

    private static void closeResultQuietly(Object res) {
        if (res == null) return;
        try {
            Object hb = res.getClass().getMethod("getHardwareBuffer").invoke(res);
            if (hb instanceof HardwareBuffer) ((HardwareBuffer) hb).close();
        } catch (Throwable ignored) {}
    }

    private static Bitmap captureWithInternalApi(Object wm, int displayId) throws Exception {
        Class<?> internalClass = Class.forName(INTERNAL_CLASS);
        Class<?> builderClass = Class.forName("android.window.ScreenCaptureInternal$DisplayCaptureArgs$Builder");
        IBinder token = (IBinder) Class.forName("android.view.SurfaceControl")
                .getMethod("getInternalDisplayToken").invoke(null);
        Constructor<?> ctor = builderClass.getDeclaredConstructor(IBinder.class);
        ctor.setAccessible(true);
        Object builder = ctor.newInstance(token);
        setBoolean(builder, "setCaptureSecureLayers", true);
        setBoolean(builder, "setAllowProtected", true);
        Object args = findMethod(builderClass, "build", 0).invoke(builder);
        Object listener = internalClass.getMethod("createSyncCaptureListener").invoke(null);
        Method captureDisplay = findMethod(wm.getClass(), "captureDisplay", 3);
        captureDisplay.invoke(wm, displayId, args, listener);
        Object shb = listener.getClass().getMethod("getBuffer").invoke(listener);
        if (shb == null) throw new IllegalStateException("Internal listener returned null buffer");
        return screenshotBufferToBitmap(shb);
    }

    private static Bitmap captureLegacy(Object wm, int displayId) throws Exception {
        Class<?> sc = Class.forName("android.window.ScreenCapture");
        Class<?> builderClass = Class.forName("android.window.ScreenCapture$CaptureArgs$Builder");
        Constructor<?> ctor = builderClass.getDeclaredConstructor();
        ctor.setAccessible(true);
        Object builder = ctor.newInstance();
        setBoolean(builder, "setCaptureSecureLayers", true);
        setBoolean(builder, "setAllowProtected", true);
        Object args = findMethod(builderClass, "build", 0).invoke(builder);
        Method createListener = sc.getDeclaredMethod("createSyncCaptureListener");
        createListener.setAccessible(true);
        Object listener = createListener.invoke(null);
        Method captureDisplay = findMethod(wm.getClass(), "captureDisplay", 3);
        captureDisplay.invoke(wm, displayId, args, listener);
        Object shb = Class.forName("android.window.ScreenCapture$SynchronousScreenCaptureListener")
                .getMethod("getBuffer").invoke(listener);
        if (shb == null) throw new IllegalStateException("Legacy listener returned null buffer");
        return screenshotBufferToBitmap(shb);
    }

    private static void setBoolean(Object target, String name, boolean value) {
        try {
            Method m = findMethod(target.getClass(), name, 1);
            if (m != null) m.invoke(target, value);
        } catch (Throwable ignored) {}
    }

    private static Bitmap hardwareBufferToBitmap(HardwareBuffer hb) {
        try {
            Bitmap wrapped = Bitmap.wrapHardwareBuffer(hb, null);
            if (wrapped == null) throw new IllegalStateException("wrapHardwareBuffer returned null");
            try {
                Bitmap copy = wrapped.copy(Bitmap.Config.ARGB_8888, false);
                if (copy == null) throw new IllegalStateException("copy returned null");
                return copy;
            } finally {
                wrapped.recycle();
            }
        } finally {
            hb.close();
        }
    }

    private static Bitmap screenshotBufferToBitmap(Object shb) throws Exception {
        Bitmap hw = (Bitmap) shb.getClass().getMethod("asBitmap").invoke(shb);
        try {
            Bitmap copy = hw.copy(Bitmap.Config.ARGB_8888, false);
            if (copy == null) throw new IllegalStateException("copy returned null");
            return copy;
        } finally {
            hw.recycle();
        }
    }

    // =========================================================================
    // Zero-latency stdin input injection (tap / swipe / key / text)
    // =========================================================================
    private static Object cachedInputManager = null;
    private static Method cachedInjectMethod = null;
    private static Method cachedSetDisplayIdMethod = null;
    private static KeyCharacterMap cachedKcm = null;

    private static void startInputListener(final int defaultDisplayId, final AtomicBoolean running) {
        final String socketName = "scrcpy_sv_" + defaultDisplayId;
        Thread serverThread = new Thread(() -> {
            LocalServerSocket server = null;
            try {
                server = new LocalServerSocket(socketName);
                while (running.get()) {
                    final LocalSocket client = server.accept();
                    if (!running.get()) {
                        try { client.close(); } catch (Throwable ignored) {}
                        break;
                    }
                    Thread clientThread = new Thread(() -> {
                        try (LocalSocket s = client;
                             BufferedReader reader = new BufferedReader(
                                     new InputStreamReader(s.getInputStream(), StandardCharsets.UTF_8))) {
                            String line;
                            while (running.get() && (line = reader.readLine()) != null) {
                                line = line.trim();
                                if (line.isEmpty()) continue;
                                try {
                                    handleInputCommand(line, defaultDisplayId);
                                } catch (Throwable t) {
                                    System.err.println("Input cmd failed (" + line + "): " + t.getMessage());
                                }
                            }
                        } catch (Throwable ignored) {}
                    }, "sv-ctrl-client");
                    clientThread.setDaemon(true);
                    clientThread.start();
                }
            } catch (Throwable t) {
                System.err.println("Control socket failed (" + socketName + "): " + t.getMessage());
            } finally {
                if (server != null) {
                    try { server.close(); } catch (Throwable ignored) {}
                }
            }
        }, "sv-ctrl-server");
        serverThread.setDaemon(true);
        serverThread.start();
    }

    private static void handleInputCommand(String line, int defaultDisplayId) throws Exception {
        String[] parts = line.split("\\s+");
        if (parts.length == 0) return;
        String cmd = parts[0];

        if ("tap".equals(cmd) && parts.length >= 3) {
            float x = Float.parseFloat(parts[1]);
            float y = Float.parseFloat(parts[2]);
            int disp = (parts.length >= 4) ? Integer.parseInt(parts[3]) : defaultDisplayId;
            long now = SystemClock.uptimeMillis();
            injectMotion(MotionEvent.ACTION_DOWN, now, now, x, y, disp);
            injectMotion(MotionEvent.ACTION_UP, now, SystemClock.uptimeMillis(), x, y, disp);
        } else if ("swipe".equals(cmd) && parts.length >= 5) {
            float x1 = Float.parseFloat(parts[1]);
            float y1 = Float.parseFloat(parts[2]);
            float x2 = Float.parseFloat(parts[3]);
            float y2 = Float.parseFloat(parts[4]);
            int durMs = (parts.length >= 6) ? Math.max(40, Math.min(2000, Integer.parseInt(parts[5]))) : 180;
            int disp = (parts.length >= 7) ? Integer.parseInt(parts[6]) : defaultDisplayId;
            int steps = Math.max(4, Math.min(30, durMs / 16));
            long stepSleep = Math.max(4L, durMs / steps);
            long downTime = SystemClock.uptimeMillis();
            injectMotion(MotionEvent.ACTION_DOWN, downTime, downTime, x1, y1, disp);
            for (int i = 1; i <= steps; i++) {
                float t = i / (float) steps;
                float cx = x1 + (x2 - x1) * t;
                float cy = y1 + (y2 - y1) * t;
                try { Thread.sleep(stepSleep); } catch (InterruptedException ignored) {}
                injectMotion(MotionEvent.ACTION_MOVE, downTime, SystemClock.uptimeMillis(), cx, cy, disp);
            }
            injectMotion(MotionEvent.ACTION_UP, downTime, SystemClock.uptimeMillis(), x2, y2, disp);
        } else if ("key".equals(cmd) && parts.length >= 2) {
            int keyCode = Integer.parseInt(parts[1]);
            int disp = (parts.length >= 3) ? Integer.parseInt(parts[2]) : defaultDisplayId;
            long now = SystemClock.uptimeMillis();
            injectKey(KeyEvent.ACTION_DOWN, keyCode, now, now, 0, disp);
            injectKey(KeyEvent.ACTION_UP, keyCode, now, SystemClock.uptimeMillis(), 0, disp);
        } else if ("text".equals(cmd) && parts.length >= 2) {
            String decoded = new String(Base64.decode(parts[1], Base64.DEFAULT), StandardCharsets.UTF_8);
            int disp = (parts.length >= 3) ? Integer.parseInt(parts[2]) : defaultDisplayId;
            if (cachedKcm == null) {
                cachedKcm = KeyCharacterMap.load(KeyCharacterMap.VIRTUAL_KEYBOARD);
            }
            KeyEvent[] events = cachedKcm.getEvents(decoded.toCharArray());
            if (events != null) {
                for (KeyEvent ev : events) {
                    setEventDisplayId(ev, disp);
                    injectEvent(ev);
                }
            }
        }
    }

    private static void injectMotion(int action, long downTime, long eventTime, float x, float y, int displayId) throws Exception {
        MotionEvent ev = MotionEvent.obtain(downTime, eventTime, action, x, y, 0);
        ev.setSource(InputDevice.SOURCE_TOUCHSCREEN);
        setEventDisplayId(ev, displayId);
        try {
            injectEvent(ev);
        } finally {
            ev.recycle();
        }
    }

    private static void injectKey(int action, int keyCode, long downTime, long eventTime, int meta, int displayId) throws Exception {
        KeyEvent ev = new KeyEvent(downTime, eventTime, action, keyCode, 0, meta,
                KeyCharacterMap.VIRTUAL_KEYBOARD, 0, 0, InputDevice.SOURCE_KEYBOARD);
        setEventDisplayId(ev, displayId);
        injectEvent(ev);
    }

    private static void setEventDisplayId(InputEvent ev, int displayId) {
        if (displayId <= 0) return;
        try {
            if (cachedSetDisplayIdMethod == null) {
                cachedSetDisplayIdMethod = InputEvent.class.getMethod("setDisplayId", int.class);
            }
            cachedSetDisplayIdMethod.invoke(ev, displayId);
        } catch (Throwable ignored) {}
    }

    private static void injectEvent(InputEvent ev) throws Exception {
        if (cachedInputManager == null || cachedInjectMethod == null) {
            Object im = null;
            try {
                Class<?> img = Class.forName("android.hardware.input.InputManagerGlobal");
                im = img.getMethod("getInstance").invoke(null);
            } catch (Throwable ignored) {}
            if (im == null) {
                Class<?> imCls = Class.forName("android.hardware.input.InputManager");
                im = imCls.getMethod("getInstance").invoke(null);
            }
            if (im == null) throw new IllegalStateException("InputManager unavailable");
            cachedInputManager = im;
            cachedInjectMethod = im.getClass().getMethod("injectInputEvent", InputEvent.class, int.class);
        }
        // INJECT_INPUT_EVENT_MODE_ASYNC = 0
        cachedInjectMethod.invoke(cachedInputManager, ev, 0);
    }
}
