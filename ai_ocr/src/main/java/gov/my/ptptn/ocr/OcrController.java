package gov.my.ptptn.ocr;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Map;

@RestController
public class OcrController {
    private static final Logger log = LoggerFactory.getLogger(OcrController.class);

    private final OcrService service;
    private final byte[] apiKey;

    public OcrController(OcrService service, @Value("${ocr.api-key}") String apiKey) {
        this.service = service;
        this.apiKey = apiKey.getBytes(StandardCharsets.UTF_8);
    }

    /** /ocr inside the cluster; the ingress strips /be/ocr, so the same call arrives as "/". */
    @PostMapping({"/", "/ocr"})
    public OcrService.Result ocr(@RequestHeader(value = "X-Api-Key", defaultValue = "") String key,
                                 @RequestParam("application_id") long applicationId) {
        if (apiKey.length == 0 || !MessageDigest.isEqual(apiKey, key.getBytes(StandardCharsets.UTF_8))) {
            throw new OcrException(HttpStatus.UNAUTHORIZED, "missing or wrong X-Api-Key");
        }
        return service.run(applicationId);
    }

    @ExceptionHandler(OcrException.class)
    public ResponseEntity<Map<String, Object>> failed(OcrException e) {
        log.warn("OCR refused or failed: {} {}", e.status.value(), e.getMessage(), e.getCause());
        return ResponseEntity.status(e.status).body(Map.of("error", e.getMessage()));
    }
}
