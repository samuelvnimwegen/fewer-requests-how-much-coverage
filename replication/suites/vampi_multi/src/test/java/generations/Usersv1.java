package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

public class Usersv1 extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getAllUsersHappyPath() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = get("/users/v1", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.jsonPath().getList("users") != null);
    }

    @Test
    public void getAllUsersMissingAcceptHeader() {
        Response response = get("/users/v1", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 406);
    }

    @Test
    public void getAllUsersUnsupportedAcceptHeader() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "text/plain");
        Response response = get("/users/v1", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 406);
    }

    @Test
    public void getAllUsersServerDown() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        // Simulate server down by calling an invalid endpoint or similar method
        Response response = get("/users/v1/simulateServerDown", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 500);
    }

    @Test
    public void getAllUsersNoUsersInDatabase() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = get("/users/v1", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.jsonPath().getList("users").isEmpty());
    }

    @Test
    public void getAllUsersResponseStructure() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = get("/users/v1", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.jsonPath().getList("users") != null);
        Assert.assertTrue(
                response.jsonPath().getList("users", Map.class).stream()
                        .allMatch(user -> user.containsKey("email") && user.containsKey("username"))
        );
    }

    @Test
    public void getAllUsersValidEmailFormats() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = get("/users/v1", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        response.jsonPath().getList("users", Map.class).forEach(user -> {
            String email = user.get("email").toString();
            Assert.assertTrue(email.matches("^[A-Za-z0-9+_.-]+@[A-Za-z0-9.-]+$"));
        });
    }

    @Test
    public void getAllUsersUniqueUsernames() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = get("/users/v1", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        List<String> usernames = response.jsonPath().getList("users.username");
        Set<String> uniqueUsernames = usernames.stream().collect(Collectors.toSet());
        Assert.assertEquals(usernames.size(), uniqueUsernames.size());
    }

    @Test
    public void getAllUsersNoSensitiveInformation() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = get("/users/v1", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertFalse(response.asString().contains("password"));
        Assert.assertFalse(response.asString().contains("personal identification number"));
    }

    @Test
    public void getAllUsersLargeDataset() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = get("/users/v1", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.jsonPath().getList("users").size() > 1000); // Assuming we expect a large dataset
    }
}