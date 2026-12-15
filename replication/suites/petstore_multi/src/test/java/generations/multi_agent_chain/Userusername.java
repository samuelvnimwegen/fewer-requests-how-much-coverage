package generations.multi_agent_chain;

import client.RestAssuredClient;
import io.restassured.http.ContentType;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;
import java.util.Map;


public class Userusername extends RestAssuredClient {

    @Test
    public void getUserJohnDoe() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/user/john_doe", null, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getUserJaneSmith() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/user/jane_smith", null, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getUserAdmin() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/user/admin", null, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getUserGuest() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/user/guest", null, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getUserJohnDoeWithInactive() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Map<String, Object> params = Map.of("includeInactive", true);
        Response response = get("/user/john_doe", params, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getUserJaneSmithWithFields() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Map<String, Object> params = Map.of("includeInactive", false, "fields", "name,email");
        Response response = get("/user/jane_smith", params, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserJohnDoe() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String data = "{\"name\": \"FixtureGivenOne FixtureFamilyOne\", \"email\": \"fixture20\u0040example.invalid\"}";
        Response response = post("/user/john_doe", null, headers, data);
        Assert.assertEquals(response.getStatusCode(), 201);
    }

    @Test
    public void createUserJaneSmithWithNotify() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String data = "{\"name\": \"FixtureGivenTwo FixtureFamilyTwo\", \"email\": \"fixture21\u0040example.invalid\"}";
        Map<String, Object> params = Map.of("notify", true);
        Response response = post("/user/jane_smith", params, headers, data);
        Assert.assertEquals(response.getStatusCode(), 201);
    }

    @Test
    public void createUserJohnDoeWithTags() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String data = "{\"name\": \"FixtureGivenOne FixtureFamilyOne\", \"email\": \"fixture20\u0040example.invalid\"}";
        Map<String, Object> params = Map.of("notify", true, "tags", new String[]{"new", "user"});
        Response response = post("/user/john_doe", params, headers, data);
        Assert.assertEquals(response.getStatusCode(), 201);
    }

    @Test
    public void deleteUserJohnDoe() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = delete("/user/john_doe", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 204);
    }

    @Test
    public void deleteUserJaneSmithWithForce() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Map<String, Object> params = Map.of("force", true);
        Response response = delete("/user/jane_smith", params, headers, null);
        Assert.assertEquals(response.getStatusCode(), 204);
    }

    @Test
    public void deleteUserJohnDoeWithForceAndNotify() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Map<String, Object> params = Map.of("force", true, "notify", true);
        Response response = delete("/user/john_doe", params, headers, null);
        Assert.assertEquals(response.getStatusCode(), 204);
    }

    @Test
    public void getUserUnknownUser() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/user/unknown_user", null, headers);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void createUserJohnDoeWithMissingData() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String data = "{}";
        Response response = post("/user/john_doe", null, headers, data);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void deleteUserUnknownUser() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = delete("/user/unknown_user", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }
}