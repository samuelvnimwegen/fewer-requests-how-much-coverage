package generations.multi_agent_chain;

import client.RestAssuredClient;
import io.restassured.http.ContentType;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;
import java.util.Map;


public class Usercreatewithlist extends RestAssuredClient {

    private final String BASE_URL = "/user/createWithList";
    private final Map<String, Object> headers = Map.of(
            "Content-Type", "application/json",
            "Accept", "application/json",
            "X-Requested-With", "XMLHttpRequest",
            "User-Agent", "<user-agent-string>"
    );

    @Test
    public void testCreateUserWithValidList() {
        String userList = "[{\"id\":1,\"username\":\"user1\"},{\"id\":2,\"username\":\"user2\"}]";
        Response response = post(BASE_URL, null, headers, userList);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void testCreateUserWithEmptyList() {
        String userList = "[]";
        Response response = post(BASE_URL, null, headers, userList);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void testCreateUserWithInvalidData() {
        String userList = "[{\"id\":1,\"username\":\"\"}]"; // Invalid username
        Response response = post(BASE_URL, null, headers, userList);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void testCreateUserWithDuplicateIDs() {
        String userList = "[{\"id\":1,\"username\":\"user1\"},{\"id\":1,\"username\":\"user2\"}]"; // Duplicate ID
        Response response = post(BASE_URL, null, headers, userList);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void testCreateUserWithInvalidJSON() {
        String userList = "[{\"id\":1,\"username\":\"user1\"}"; // Invalid JSON
        Response response = post(BASE_URL, null, headers, userList);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void testCreateUserWithXMLAcceptHeader() {
        Map<String, Object> xmlHeaders = Map.of(
                "Content-Type", "application/json",
                "Accept", "application/xml",
                "X-Requested-With", "XMLHttpRequest",
                "User-Agent", "<user-agent-string>"
        );
        String userList = "[{\"id\":1,\"username\":\"user1\"},{\"id\":2,\"username\":\"user2\"}]";
        Response response = post(BASE_URL, null, xmlHeaders, userList);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void testCreateUserWithUnsupportedContentType() {
        Map<String, Object> unsupportedHeaders = Map.of(
                "Content-Type", "application/xml",
                "Accept", "application/json",
                "X-Requested-With", "XMLHttpRequest",
                "User-Agent", "<user-agent-string>"
        );
        String userList = "[{\"id\":1,\"username\":\"user1\"},{\"id\":2,\"username\":\"user2\"}]";
        Response response = post(BASE_URL, null, unsupportedHeaders, userList);
        Assert.assertEquals(response.getStatusCode(), 415);
    }

    @Test
    public void testCreateUserWithoutUserList() {
        Response response = post(BASE_URL, null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void testCreateUserWithInvalidUserAgent() {
        Map<String, Object> invalidUserAgentHeaders = Map.of(
                "Content-Type", "application/json",
                "Accept", "application/json",
                "X-Requested-With", "XMLHttpRequest",
                "User-Agent", "invalid-user-agent"
        );
        String userList = "[{\"id\":1,\"username\":\"user1\"},{\"id\":2,\"username\":\"user2\"}]";
        Response response = post(BASE_URL, null, invalidUserAgentHeaders, userList);
        Assert.assertEquals(response.getStatusCode(), 200);
    }
}