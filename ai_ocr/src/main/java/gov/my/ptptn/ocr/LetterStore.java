package gov.my.ptptn.ocr;

import com.jcraft.jsch.ChannelSftp;
import com.jcraft.jsch.JSch;
import com.jcraft.jsch.JSchException;
import com.jcraft.jsch.Session;
import com.jcraft.jsch.SftpException;
import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.core.env.Environment;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

import java.io.ByteArrayOutputStream;
import java.util.concurrent.ConcurrentLinkedDeque;

/**
 * Reads offer letters over SFTP (file.server.* in storage.properties). Host key checking off, as the other services.
 * Connections are kept and reused, one letter at a time each, so there are never more than ocr.max-parallel.
 */
@Component
public class LetterStore {
    private static final Logger log = LoggerFactory.getLogger(LetterStore.class);
    private static final int TIMEOUT_MS = 15_000;
    private static final long MAX_BYTES = 20L * 1024 * 1024;

    private record Connection(Session session, ChannelSftp sftp) {
    }

    private final Environment env;
    private final ConcurrentLinkedDeque<Connection> idle = new ConcurrentLinkedDeque<>();

    public LetterStore(Environment env) {
        this.env = env;
    }

    public byte[] get(String path) {
        if (!path.matches("(?i)/myptptn/uploads/[A-Za-z0-9_./-]+\\.pdf") || path.contains("..")) {
            throw new OcrException(HttpStatus.UNPROCESSABLE_ENTITY, "unexpected offer letter path");
        }
        String file = env.getProperty("file.server.root-directory", "/storage").replaceAll("/+$", "") + path;
        for (Connection kept = idle.pollFirst(); kept != null; kept = idle.pollFirst()) {
            if (kept.session().isConnected() && kept.sftp().isConnected()) {
                try {
                    return read(kept, file);
                } catch (SftpException e) {
                    log.info("a kept file server connection was lost, trying another: {}", e.toString());
                }
            } else {
                kept.session().disconnect();
            }
        }
        try {
            return read(connect(), file);
        } catch (SftpException e) {
            throw new OcrException(HttpStatus.BAD_GATEWAY, "could not read from the file server", e);
        } catch (JSchException e) {
            throw new OcrException(HttpStatus.BAD_GATEWAY, "could not connect to the file server", e);
        }
    }

    /** Keeps the connection for the next letter, or closes it when it failed. */
    private byte[] read(Connection connection, String file) throws SftpException {
        boolean usable = false;
        try {
            if (connection.sftp().stat(file).getSize() > MAX_BYTES) {
                usable = true;
                throw new OcrException(HttpStatus.UNPROCESSABLE_ENTITY, "the offer letter is larger than 20 MB");
            }
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            connection.sftp().get(file, out);
            usable = true;
            return out.toByteArray();
        } catch (SftpException e) {
            if (e.id == ChannelSftp.SSH_FX_NO_SUCH_FILE) {
                usable = true;
                throw new OcrException(HttpStatus.NOT_FOUND, "the offer letter is not on the file server");
            }
            throw e;
        } finally {
            if (usable) {
                idle.addFirst(connection);
            } else {
                connection.session().disconnect();
            }
        }
    }

    private Connection connect() throws JSchException {
        Session session = new JSch().getSession(env.getRequiredProperty("file.server.username"),
                env.getRequiredProperty("file.server.host"), env.getProperty("file.server.port", Integer.class, 22));
        try {
            session.setConfig("StrictHostKeyChecking", "no");
            session.setPassword(env.getRequiredProperty("file.server.password"));
            // also sends a keep-alive when idle, and drops a server that stops answering
            session.setServerAliveInterval(TIMEOUT_MS);
            session.setDaemonThread(true);
            session.connect(TIMEOUT_MS);
            ChannelSftp sftp = (ChannelSftp) session.openChannel("sftp");
            sftp.connect(TIMEOUT_MS);
            return new Connection(session, sftp);
        } catch (JSchException | RuntimeException e) {
            session.disconnect();
            throw e;
        }
    }

    @PreDestroy
    void close() {
        for (Connection c = idle.pollFirst(); c != null; c = idle.pollFirst()) {
            c.session().disconnect();
        }
    }
}
