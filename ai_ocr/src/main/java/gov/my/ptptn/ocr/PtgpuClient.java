package gov.my.ptptn.ocr;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.List;
import java.util.Map;

/** Asks the model on ptgpu (OpenAI-compatible API) for one JSON object. */
@Component
public class PtgpuClient {
    private static final Logger log = LoggerFactory.getLogger(PtgpuClient.class);
    private static final int ATTEMPTS = 3;

    private final HttpClient http = HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(10)).build();
    private final ObjectMapper json;
    private final String baseUrl;
    private final String model;
    private final String apiKey;
    private final Duration timeout;

    public PtgpuClient(ObjectMapper json, @Value("${ptgpu.base-url}") String baseUrl,
                       @Value("${ptgpu.model}") String model, @Value("${ptgpu.api-key}") String apiKey,
                       @Value("${ptgpu.timeout}") Duration timeout) {
        this.json = json;
        this.baseUrl = baseUrl;
        this.model = model;
        this.apiKey = apiKey;
        this.timeout = timeout;
    }

    public static Map<String, Object> text(String text) {
        return Map.of("type", "text", "text", text);
    }

    public static Map<String, Object> jpeg(String base64) {
        return Map.of("type", "image_url", "image_url", Map.of("url", "data:image/jpeg;base64," + base64));
    }

    public JsonNode ask(List<Map<String, Object>> content) {
        Exception last = null;
        for (int attempt = 1; attempt <= ATTEMPTS; attempt++) {
            try {
                HttpRequest request = HttpRequest.newBuilder(URI.create(baseUrl + "/chat/completions"))
                        .timeout(timeout)
                        .header("Authorization", "Bearer " + apiKey)
                        .header("Content-Type", "application/json")
                        .POST(HttpRequest.BodyPublishers.ofByteArray(json.writeValueAsBytes(Map.of(
                                "model", model,
                                "temperature", 0,
                                "max_tokens", 1500,
                                "response_format", Map.of("type", "json_object"),
                                "chat_template_kwargs", Map.of("enable_thinking", false),
                                "messages", List.of(Map.of("role", "user", "content", content))))))
                        .build();
                HttpResponse<String> response = http.send(request, HttpResponse.BodyHandlers.ofString());
                if (response.statusCode() != 200) {
                    throw new IOException("HTTP " + response.statusCode());
                }
                JsonNode answer = json.readTree(json.readTree(response.body())
                        .at("/choices/0/message/content").asText());
                if (!answer.isObject()) {
                    throw new IOException("the answer is not a JSON object");
                }
                return answer;
            } catch (IOException e) {
                last = e;
                log.warn("ptgpu attempt {}/{} failed: {}", attempt, ATTEMPTS, e.toString());
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new OcrException(HttpStatus.SERVICE_UNAVAILABLE, "interrupted");
            }
        }
        throw new OcrException(HttpStatus.BAD_GATEWAY, "ptgpu did not give a usable answer", last);
    }
}
