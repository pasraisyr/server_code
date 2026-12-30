package gov.my.ptptn.ocr;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import gov.my.ptptn.ocr.ApplicationRepository.Application;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;

/** Reads the offer letter of an application, compares it with the application and saves the score. */
@Service
public class OcrService {
    private static final Logger log = LoggerFactory.getLogger(OcrService.class);

    static final String PROMPT = """
            This is a Malaysian higher-education offer letter (surat tawaran).
            Return one JSON object with exactly these keys. Copy values as printed; use null if the letter does not show it.
            {
             "name": "student's full name",
             "ic": "student's MyKad number, 12 digits without dashes. A matric or reference number is NOT an IC",
             "institution_name": "the institution making the offer, with campus if shown",
             "programme_name": "programme offered",
             "level": "Foundation, Diploma, Degree, Master, PhD or other",
             "study_mode": "full time, part time or distance, as printed",
             "duration": "length of study, as printed",
             "intake": "intake session or study start date",
             "registration_date": "registration / reporting date",
             "reference_no": "letter reference number",
             "letter_date": "date of the letter"
            }""";
    static final List<String> FIELDS = List.of("name", "ic", "institution_name", "programme_name", "level",
            "study_mode", "duration", "intake", "registration_date", "reference_no", "letter_date");
    private static final String SAME_INSTITUTION = """
            Are these the same Malaysian education institution? Translations and acronyms count as the same; \
            ignore campus, branch and address. A university and a differently registered college are not the same. \
            Answer as JSON: {"same": true} or {"same": false}""";
    private static final String SAME_PROGRAMME = """
            Are these the same study programme? Malay and English names of the same programme count as the same, \
            as do added or missing honours wording, programme codes and partner university names. \
            A different level, field or specialisation is not the same. \
            Answer as JSON: {"same": true} or {"same": false}""";

    /** match: true = the letter supports the entry, false = it differs, null = cannot be compared. */
    public record Result(long applicationId, String ocrscore, int updatedRows, String method,
                         Map<String, String> extracted, Map<String, String> reference, Map<String, Boolean> match) {
    }

    private final AgihanRepository agihan;
    private final ApplicationRepository applications;
    private final InstitutionRepository institutions;
    private final LetterStore letters;
    private final PdfReader pdfs;
    private final PtgpuClient ptgpu;
    private final ObjectMapper json;
    private final Semaphore slots;

    public OcrService(AgihanRepository agihan, ApplicationRepository applications, InstitutionRepository institutions,
                      LetterStore letters, PdfReader pdfs, PtgpuClient ptgpu, ObjectMapper json,
                      @Value("${ocr.max-parallel}") int maxParallel) {
        this.agihan = agihan;
        this.applications = applications;
        this.institutions = institutions;
        this.letters = letters;
        this.pdfs = pdfs;
        this.ptgpu = ptgpu;
        this.json = json;
        this.slots = new Semaphore(maxParallel, true);
    }

    public Result run(long id) {
        try {
            if (!slots.tryAcquire(30, TimeUnit.SECONDS)) {
                throw new OcrException(HttpStatus.SERVICE_UNAVAILABLE, "busy, try again shortly");
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new OcrException(HttpStatus.SERVICE_UNAVAILABLE, "interrupted");
        }
        try {
            return process(id);
        } catch (RuntimeException e) {
            log.warn("OCR application_id={} step=failed reason={}", id, toJson(String.valueOf(e.getMessage())));
            throw e;
        } finally {
            slots.release();
        }
    }

    private Result process(long id) {
        long start = System.nanoTime();
        if (!agihan.exists(id)) {
            throw new OcrException(HttpStatus.NOT_FOUND, "application " + id + " is not in agihan_ppn");
        }
        Application application = applications.find(id).orElseThrow(() ->
                new OcrException(HttpStatus.NOT_FOUND, "application " + id + " has no course details"));
        if (application.letterPath().isEmpty()) {
            throw new OcrException(HttpStatus.NOT_FOUND, "application " + id + " has no offer letter");
        }
        Map<String, String> reference = reference(application);
        log.info("OCR application_id={} step=start path={} reference={}", id, application.letterPath(), toJson(reference));

        byte[] pdf = letters.get(application.letterPath());
        PdfReader.Letter letter = pdfs.read(pdf);
        log.info("OCR application_id={} step=letter bytes={} method={} text_chars={} images={}", id, pdf.length,
                letter.method(), letter.text().length(), letter.images().size());

        Map<String, String> extracted = extract(letter);
        log.info("OCR application_id={} step=extracted data={}", id, toJson(extracted));

        Map<String, Boolean> match = check(extracted, reference, letter.text());
        String score = score(match);
        // nothing could be compared: that is not a score of 0, so nothing is written
        int rows = score == null ? 0 : agihan.saveScore(id, score);
        log.info("OCR application_id={} step=done ocrscore={} updated_rows={} match={} ms={}", id, score, rows,
                toJson(match), (System.nanoTime() - start) / 1_000_000);
        return new Result(id, score, rows, letter.method(), extracted, reference, match);
    }

    /** What the application says, as ptai/ocr/query.md builds it. */
    private Map<String, String> reference(Application a) {
        String programme = a.programme(); // cut at 75 characters in ionline
        String full = institutions.course(a.institutionCode(), a.courseCode());
        if (full.toUpperCase().startsWith(programme.toUpperCase())) {
            programme = full;
        }
        Map<String, String> r = new LinkedHashMap<>();
        r.put("institution_name", institutions.institution(a.institutionCode()));
        r.put("ic", a.ic());
        r.put("name", a.name());
        r.put("programme_name", programme.replaceFirst("^(SEPENUH MASA|SEPARUH MASA|PJJ)\\s*-?\\s*", ""));
        r.put("level", level(a.level()));
        r.put("study_mode", switch (a.courseType()) {
            case "1" -> "SEPENUH MASA";
            case "2" -> "SEPARUH MASA";
            case "3" -> "PJJ";
            default -> "";
        });
        r.put("duration", a.duration());
        r.put("intake", a.startDate().substring(0, Math.min(10, a.startDate().length())));
        return r;
    }

    static String level(String code) {
        return switch (code) {
            case "1", "3" -> "Foundation";
            case "2", "A", "B", "X", "Y", "Z" -> "Diploma";
            case "4", "C", "D", "R", "O" -> "Degree";
            case "E", "F", "H", "I", "M" -> "Master";
            case "J", "K", "L", "T" -> "PhD";
            default -> "Other";
        };
    }

    private Map<String, String> extract(PdfReader.Letter letter) {
        List<Map<String, Object>> content = new ArrayList<>();
        if (letter.images().isEmpty()) {
            content.add(PtgpuClient.text("LETTER TEXT:\n" + letter.text()));
        }
        letter.images().forEach(image -> content.add(PtgpuClient.jpeg(image)));
        content.add(PtgpuClient.text(PROMPT));
        JsonNode answer = ptgpu.ask(content);

        Map<String, String> data = new LinkedHashMap<>();
        for (String field : FIELDS) {
            JsonNode value = answer.path(field);
            data.put(field, value.isValueNode() && !value.isNull() ? value.asText()
                    : value.isContainerNode() ? value.toString() : null);
        }
        String ic = data.get("ic");
        if (ic != null && Comparer.digits(ic).length() == 12) {
            data.put("ic", Comparer.digits(ic));
        }
        // the text layer is exact: prefer it when the model missed or mistyped the number
        Set<String> printed = Comparer.mykads(letter.text());
        if (printed.size() == 1) {
            data.put("ic", printed.iterator().next());
        }
        return data;
    }

    /** text is the letter's text layer, empty for a scanned letter. */
    Map<String, Boolean> check(Map<String, String> data, Map<String, String> reference, String text) {
        Map<String, Boolean> match = new LinkedHashMap<>();
        reference.forEach((field, value) -> match.put(field, Comparer.compare(field, data.get(field), value)));
        // the start month may be printed as the reporting date rather than as the intake
        if (!Boolean.TRUE.equals(match.get("intake"))) {
            Boolean registered = Comparer.compare("intake", data.get("registration_date"), reference.get("intake"));
            if (registered != null) {
                match.put("intake", registered);
            }
        }
        // an IC or name printed anywhere on the letter is a correct entry, whatever the model picked
        String page = Comparer.squash(text);
        for (String field : List.of("ic", "name")) {
            String value = Comparer.squash(reference.get(field));
            if (!value.isEmpty() && (page.contains(value)
                    || field.equals("ic") && Comparer.mykads(text).contains(value))) {
                match.put(field, true);
            }
        }
        // translations need the model
        if (Boolean.FALSE.equals(match.get("institution_name"))) {
            match.put("institution_name", same(data, reference, "institution_name", SAME_INSTITUTION));
        }
        if (Boolean.FALSE.equals(match.get("programme_name"))) {
            match.put("programme_name", same(data, reference, "programme_name", SAME_PROGRAMME));
        }
        return match;
    }

    private boolean same(Map<String, String> data, Map<String, String> reference, String field, String question) {
        JsonNode same = ptgpu.ask(List.of(PtgpuClient.text(
                "Letter: " + data.get(field) + "\nRecord: " + reference.get(field) + "\n" + question))).path("same");
        return same.isBoolean() && same.booleanValue();
    }

    /** Percentage of the comparable fields the letter supports; fits ocrscore VARCHAR(4): "100", "87.5". */
    static String score(Map<String, Boolean> match) {
        long compared = match.values().stream().filter(Objects::nonNull).count();
        if (compared == 0) {
            return null;
        }
        long correct = match.values().stream().filter(Boolean.TRUE::equals).count();
        BigDecimal percent = BigDecimal.valueOf(100 * correct)
                .divide(BigDecimal.valueOf(compared), 1, RoundingMode.HALF_EVEN).stripTrailingZeros();
        return percent.toPlainString();
    }

    private String toJson(Object value) {
        try {
            return json.writeValueAsString(value);
        } catch (JsonProcessingException e) {
            return "?";
        }
    }
}
