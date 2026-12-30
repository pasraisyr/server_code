package gov.my.ptptn.ocr;

import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.util.FileSystemUtils;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.List;
import java.util.concurrent.TimeUnit;
import java.util.stream.Stream;

/** Turns a letter into text, or into page images when it is a scan. Uses poppler, as extract_ocr.py does. */
@Component
public class PdfReader {
    private static final String MAX_PAGES = "4"; // the details are on the first pages of a letter
    private static final int MIN_TEXT = 100;     // a page with less text than this is treated as a scan
    private static final String DPI = "200";

    /** text is empty for a scanned letter; images holds base64 JPEGs, empty for a text letter. */
    public record Letter(String text, List<String> images) {
        public String method() {
            return images.isEmpty() ? "text" : "image";
        }
    }

    public Letter read(byte[] pdf) {
        Path dir = null;
        try {
            dir = Files.createTempDirectory("letter");
            Path file = Files.write(dir.resolve("letter.pdf"), pdf);
            Path out = dir.resolve("letter.txt");
            run("pdftotext", "-layout", "-enc", "UTF-8", "-l", MAX_PAGES, file.toString(), out.toString());
            List<String> pages = pages(Files.readString(out, StandardCharsets.UTF_8));
            if (!pages.isEmpty() && pages.stream().allMatch(p -> p.strip().length() >= MIN_TEXT)) {
                return new Letter(String.join("\n\f\n", pages), List.of());
            }
            run("pdftoppm", "-r", DPI, "-jpeg", "-l", MAX_PAGES, file.toString(), dir.resolve("p").toString());
            List<String> images = new ArrayList<>();
            try (Stream<Path> files = Files.list(dir)) {
                for (Path p : files.filter(f -> f.toString().endsWith(".jpg")).sorted().toList()) {
                    images.add(Base64.getEncoder().encodeToString(Files.readAllBytes(p)));
                }
            }
            if (images.isEmpty()) {
                throw new OcrException(HttpStatus.UNPROCESSABLE_ENTITY, "the offer letter has no pages");
            }
            return new Letter("", images);
        } catch (IOException e) {
            throw new OcrException(HttpStatus.INTERNAL_SERVER_ERROR, "could not process the offer letter", e);
        } finally {
            if (dir != null) {
                FileSystemUtils.deleteRecursively(dir.toFile());
            }
        }
    }

    static List<String> pages(String text) {
        List<String> pages = new ArrayList<>(Arrays.asList(text.split("\f", -1)));
        if (pages.get(pages.size() - 1).isBlank()) {
            pages.remove(pages.size() - 1);
        }
        return pages;
    }

    /** Applicants upload these files, so memory (KB) and time are capped: one bad PDF must not take the pod down. */
    private static void run(String... command) throws IOException {
        List<String> all = new ArrayList<>(List.of("sh", "-c", "ulimit -v 400000 2>/dev/null; exec \"$@\"", "sh"));
        all.addAll(List.of(command));
        Process process = new ProcessBuilder(all).redirectOutput(ProcessBuilder.Redirect.DISCARD)
                .redirectError(ProcessBuilder.Redirect.DISCARD).start();
        try {
            if (!process.waitFor(60, TimeUnit.SECONDS) || process.exitValue() != 0) {
                throw new OcrException(HttpStatus.UNPROCESSABLE_ENTITY, "the offer letter is not a readable PDF");
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new OcrException(HttpStatus.SERVICE_UNAVAILABLE, "interrupted");
        } finally {
            process.destroyForcibly();
        }
    }
}
