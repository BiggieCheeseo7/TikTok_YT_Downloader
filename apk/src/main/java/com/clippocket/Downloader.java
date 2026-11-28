package com.clippocket;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.net.Uri;
import android.os.Environment;
import android.provider.MediaStore;
import com.yausername.ffmpeg.FFmpeg;
import com.yausername.youtubedl_android.YoutubeDL;
import com.yausername.youtubedl_android.YoutubeDLRequest;
import java.io.File;
import java.io.IOException;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URI;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.regex.Pattern;
import org.json.JSONTokener;

final class Downloader implements AutoCloseable {
    private static final long MAX_FILE_SIZE = 64L * 1024 * 1024;
    private static final int JOB_TIMEOUT_SECONDS = 150;
    private static final String LINK_ERROR = "Paste a public YouTube or TikTok video link.";
    private static final String SIZE_ERROR = "This download exceeds the 64 MB file limit.";
    private static final Pattern YOUTUBE_ID = Pattern.compile("[A-Za-z0-9_-]{11}");
    private static final Pattern TIKTOK_VIDEO = Pattern.compile("/(?:@[A-Za-z0-9_.-]{1,64}|share)/video/[0-9]{8,24}");
    private static final Pattern TIKTOK_SHORT = Pattern.compile("(?:/t)?/[A-Za-z0-9_]{3,32}");
    private static final Set<String> TIKTOK_HOSTS = Set.of("tiktok.com", "www.tiktok.com", "m.tiktok.com");
    private static final Set<String> TIKTOK_SHARE_HOSTS = Set.of("vm.tiktok.com", "vt.tiktok.com");
    private static final Set<String> YOUTUBE_HOSTS = Set.of("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be");
    private static final ExecutorService JOBS = Executors.newSingleThreadExecutor();
    private static final ScheduledExecutorService TIMER = Executors.newSingleThreadScheduledExecutor();
    private static final AtomicBoolean BUSY = new AtomicBoolean();
    private static boolean initialized;

    private final Context context;
    private volatile boolean closed;
    private volatile String activeProcess;

    Downloader(Context context) {
        this.context = context;
    }

    interface Status {
        void update(String kind, String message);
    }

    void submit(String input, String format, Status status) {
        if (closed) return;
        final URI source;
        try {
            if (!"mp4".equals(format) && !"mp3".equals(format)) throw new IOException("Choose MP4 or MP3.");
            source = normalize(input);
        } catch (IOException error) {
            status.update("error", error.getMessage());
            return;
        }
        if (!BUSY.compareAndSet(false, true)) {
            status.update("error", "A clip is already downloading. Try again when it finishes.");
            return;
        }
        status.update("working", "Preparing your clip. Keep ClipPocket open.");
        JOBS.execute(() -> download(source, format, status));
    }

    private void download(URI source, String format, Status status) {
        File directory = null;
        String failure = null;
        try {
            if (closed) return;
            init(context);
            URI video = source.getHost().equals("www.youtube.com") ? source : resolveTikTokLink(source);
            directory = Files.createTempDirectory(context.getCacheDir().toPath(), "clip-").toFile();
            String id = UUID.randomUUID().toString();
            activeProcess = id;
            File work = directory;
            var timedOut = new AtomicBoolean();
            var tooLarge = new AtomicBoolean();
            long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(JOB_TIMEOUT_SECONDS);
            var watchdog = TIMER.scheduleAtFixedRate(() -> {
                if (totalSize(work) > 3 * MAX_FILE_SIZE) tooLarge.set(true);
                if (System.nanoTime() >= deadline) timedOut.set(true);
                if (closed || tooLarge.get() || timedOut.get()) YoutubeDL.getInstance().destroyProcessById(id);
            }, 1, 1, TimeUnit.SECONDS);
            try {
                if (closed) return;
                YoutubeDL.getInstance().execute(request(video, format, directory), id, false, null);
            } catch (Exception error) {
                if (timedOut.get()) throw new IOException("This download took too long. Try a shorter clip.");
                if (tooLarge.get()) throw new IOException(SIZE_ERROR);
                throw new IOException(explain(error), error);
            } finally {
                watchdog.cancel(false);
                activeProcess = null;
            }
            if (closed) return;
            File media = new File(directory, "media." + format);
            if (media.length() > MAX_FILE_SIZE) throw new IOException(SIZE_ERROR);
            if (!media.isFile() || media.length() == 0) throw new IOException("The platform did not provide a downloadable clip.");
            save(media, format, filename(directory, format));
        } catch (IOException error) {
            failure = error.getMessage();
        } catch (Exception | LinkageError error) {
            failure = "ClipPocket could not initialize the downloader on this phone.";
        } finally {
            if (directory != null) removeWork(directory);
            BUSY.set(false);
        }
        if (!closed) {
            status.update(failure == null ? "success" : "error",
                failure == null ? "Saved to Downloads. Open My Files to find your clip." : failure);
        }
    }

    private static synchronized void init(Context context) throws Exception {
        if (initialized) return;
        YoutubeDL.getInstance().init(context);
        FFmpeg.getInstance().init(context);
        initialized = true;
    }

    private static YoutubeDLRequest request(URI video, String format, File directory) {
        YoutubeDLRequest request = new YoutubeDLRequest(video.toString());
        for (String option : new String[] {"--ignore-config", "--no-plugin-dirs", "--no-remote-components",
                "--no-cache-dir", "--no-playlist", "--no-cookies", "--no-simulate",
                "--abort-on-unavailable-fragments", "--no-progress"}) request.addOption(option);
        request.addOption("--use-extractors", video.getHost().equals("www.youtube.com") ? "youtube" : "TikTok");
        request.addOption("--socket-timeout", "12");
        request.addOption("--retries", "1");
        request.addOption("--extractor-retries", "1");
        request.addOption("--fragment-retries", "1");
        request.addOption("--match-filters", "!is_live & duration <= 300");
        request.addOption("--max-filesize", "64M");
        request.addOption("--output", new File(directory, "media.%(ext)s").toString());
        request.addCommands(List.of("--print-to-file", "after_move:%(title)j", new File(directory, "title.json").toString()));
        if (format.equals("mp3")) {
            request.addOption("--format", "bestaudio/best");
            request.addOption("--extract-audio");
            request.addOption("--audio-format", "mp3");
        } else {
            request.addOption("--format", "bv[ext=mp4][vcodec^=avc1]+ba[ext=m4a]/b[ext=mp4][vcodec^=avc1]/bv+ba/b");
            request.addOption("--format-sort", "res:1080,codec:h264:aac");
            request.addOption("--merge-output-format", "mp4");
            request.addOption("--recode-video", "mp4");
        }
        return request;
    }

    static URI normalize(String raw) throws IOException {
        if (raw == null || raw.length() > 4096) throw new IOException(LINK_ERROR);
        try {
            URI parsed = URI.create(raw.trim());
            String host = parsed.getHost();
            String scheme = parsed.getScheme();
            if (host == null || scheme == null || !Set.of("http", "https").contains(scheme.toLowerCase(Locale.ROOT))
                    || parsed.getPort() != -1 || parsed.getUserInfo() != null) throw new IOException(LINK_ERROR);
            host = host.toLowerCase(Locale.ROOT);
            String path = parsed.getRawPath().replaceFirst("/$", "");
            if (YOUTUBE_HOSTS.contains(host)) {
                String id = "";
                if (host.equals("youtu.be") && path.startsWith("/")) id = path.substring(1);
                else if (path.startsWith("/shorts/")) id = path.substring(8);
                else if (path.equals("/watch") && parsed.getRawQuery() != null) {
                    for (String part : parsed.getRawQuery().split("&")) {
                        if (!part.startsWith("v=")) continue;
                        if (!id.isEmpty()) throw new IOException(LINK_ERROR);
                        id = URLDecoder.decode(part.substring(2), "UTF-8");
                    }
                }
                if (YOUTUBE_ID.matcher(id).matches()) return URI.create("https://www.youtube.com/watch?v=" + id);
            }
            if (TIKTOK_HOSTS.contains(host) && TIKTOK_VIDEO.matcher(path).matches()) {
                return URI.create("https://www.tiktok.com" + path);
            }
            if ((TIKTOK_SHARE_HOSTS.contains(host) || (TIKTOK_HOSTS.contains(host) && path.startsWith("/t/")))
                    && TIKTOK_SHORT.matcher(path).matches()) return URI.create("https://" + host + path + "/");
        } catch (IllegalArgumentException error) {
            throw new IOException(LINK_ERROR, error);
        }
        throw new IOException(LINK_ERROR);
    }

    private static URI resolveTikTokLink(URI target) throws IOException {
        for (int hop = 0; hop < 4; hop++) {
            if (target.getHost().equals("www.tiktok.com") && TIKTOK_VIDEO.matcher(target.getPath()).matches()) return target;
            if (hop == 3 || (!TIKTOK_HOSTS.contains(target.getHost()) && !TIKTOK_SHARE_HOSTS.contains(target.getHost()))) break;
            HttpURLConnection connection = (HttpURLConnection) target.toURL().openConnection();
            try {
                connection.setRequestMethod("HEAD");
                connection.setInstanceFollowRedirects(false);
                connection.setConnectTimeout(9000);
                connection.setReadTimeout(9000);
                int code = connection.getResponseCode();
                String location = connection.getHeaderField("Location");
                if (location == null || !Set.of(301, 302, 303, 307, 308).contains(code)) break;
                target = normalize(target.resolve(location).toString());
            } catch (IOException | IllegalArgumentException error) {
                break;
            } finally {
                connection.disconnect();
            }
        }
        throw new IOException("TikTok could not open this share link. Try copying the direct video link.");
    }

    private void save(File media, String format, String name) throws IOException {
        ContentResolver resolver = context.getContentResolver();
        ContentValues values = new ContentValues();
        values.put(MediaStore.Downloads.DISPLAY_NAME, name);
        values.put(MediaStore.Downloads.MIME_TYPE, format.equals("mp4") ? "video/mp4" : "audio/mpeg");
        values.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS);
        values.put(MediaStore.Downloads.IS_PENDING, 1);
        Uri saved = null;
        boolean written = false;
        try {
            saved = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
            if (saved == null) throw new IOException("Android could not create the file in Downloads.");
            try (OutputStream out = resolver.openOutputStream(saved)) {
                if (out == null) throw new IOException("Android could not open the file in Downloads.");
                Files.copy(media.toPath(), out);
            }
            values.clear();
            values.put(MediaStore.Downloads.IS_PENDING, 0);
            if (resolver.update(saved, values, null, null) != 1) throw new IOException("Android could not publish the file in Downloads.");
            written = true;
        } catch (RuntimeException error) {
            throw new IOException("Android could not save the clip to Downloads.", error);
        } finally {
            if (saved != null && !written) resolver.delete(saved, null, null);
        }
    }

    private static String filename(File directory, String format) {
        String title = "";
        try {
            File metadata = new File(directory, "title.json");
            if (metadata.length() <= 16384) {
                Object parsed = new JSONTokener(new String(Files.readAllBytes(metadata.toPath()), StandardCharsets.UTF_8)).nextValue();
                if (parsed instanceof String) title = ((String) parsed).replaceAll("[\\p{C}/\\\\:*?\"<>|]", "-").trim();
            }
        } catch (Exception ignored) {
            // A missing or malformed title still leaves a usable clip.
        }
        int length = title.codePointCount(0, title.length());
        if (length > 40) title = title.substring(0, title.offsetByCodePoints(0, 40));
        if (title.isEmpty() || title.startsWith(".")) title = "ClipPocket";
        return title + "." + format;
    }

    private static String explain(Exception error) {
        String details = String.valueOf(error.getMessage()).toLowerCase(Locale.ROOT);
        if (details.contains("max-filesize") || details.contains("file is larger")) return SIZE_ERROR;
        if (details.contains("does not pass") || details.contains("match filter")) return "Choose a recorded clip up to five minutes long.";
        if (details.contains("sign in") || details.contains("private") || details.contains("restricted")) return "This clip is private or restricted. Try a public clip.";
        if (details.contains("timed out") || details.contains("unable to connect") || details.contains("certificate") || details.contains("network")) {
            return "Could not connect to the video platform. Check your connection and try again.";
        }
        return "The platform did not provide a downloadable clip. Try another public link.";
    }

    private static long totalSize(File file) {
        File[] children = file.listFiles();
        if (children == null) return file.length();
        long size = 0;
        for (File child : children) size += totalSize(child);
        return size;
    }

    private static void removeWork(File file) {
        File[] children = file.listFiles();
        if (children != null) for (File child : children) removeWork(child);
        file.delete();
    }

    @Override public void close() {
        closed = true;
        String id = activeProcess;
        if (id != null) YoutubeDL.getInstance().destroyProcessById(id);
    }
}
