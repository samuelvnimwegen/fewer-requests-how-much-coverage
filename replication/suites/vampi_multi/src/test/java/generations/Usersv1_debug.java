package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;
import java.util.HashMap;
import java.util.Map;

public class Usersv1_debug extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getAllUsersDebugHappyPath() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = get("/users/v1/_debug", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getBody().asString().contains("[")); // Check for array
    }

    @Test
    public void getAllUsersDebugNoUsers() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = get("/users/v1/_debug", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.getBody().asString(), "[]"); // Check for empty array
    }

    @Test
    public void getAllUsersDebugInvalidAcceptHeader() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "text/plain");
        Response response = get("/users/v1/_debug", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 406);
    }

    @Test
    public void getAllUsersDebugWithValidUser() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Object body = new HashMap<String, Object>() {{
            put("users", new Object[] { new HashMap<String, Object>() {{
                put("admin", false);
                put("email", "fixture24\u0040example.invalid");
                put("password", "pass1");
                put("username", "name1");
            }} });
        }};
        Response response = get("/users/v1/_debug", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getBody().asString().contains("fixture24\u0040example.invalid"));
    }

    @Test
    public void getAllUsersDebugInvalidEmailFormat() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Object body = new HashMap<String, Object>() {{
            put("users", new Object[] { new HashMap<String, Object>() {{
                put("admin", false);
                put("email", "invalid-email");
                put("password", "pass1");
                put("username", "name1");
            }} });
        }};
        Response response = get("/users/v1/_debug", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void getAllUsersDebugMissingRequiredFields() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Object body = new HashMap<String, Object>() {{
            put("users", new Object[] { new HashMap<String, Object>() {{
                put("admin", false);
                put("password", "pass1");
            }} });
        }};
        Response response = get("/users/v1/_debug", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void getAllUsersDebugLargeNumberOfUsers() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        // Create a large number of user objects
        Object[] users = new Object[100]; // Assuming 100 is the max limit
        for (int i = 0; i < 100; i++) {
            int finalI = i;
            users[i] = new HashMap<String, Object>() {{
                put("admin", finalI % 2 == 0);
                put("email", "mail" + finalI + "@example.invalid");
                put("password", "pass" + finalI);
                put("username", "name" + finalI);
            }};
        }
        Object body = new HashMap<String, Object>() {{
            put("users", users);
        }};
        Response response = get("/users/v1/_debug", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getAllUsersDebugUnsupportedField() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Object body = new HashMap<String, Object>() {{
            put("users", new Object[] { new HashMap<String, Object>() {{
                put("admin", false);
                put("email", "fixture24\u0040example.invalid");
                put("password", "pass1");
                put("username", "name1");
                put("unsupportedField", "value");
            }} });
        }};
        Response response = get("/users/v1/_debug", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void getAllUsersDebugEmptyPassword() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Object body = new HashMap<String, Object>() {{
            put("users", new Object[] { new HashMap<String, Object>() {{
                put("admin", false);
                put("email", "fixture24\u0040example.invalid");
                put("password", "");
                put("username", "name1");
            }} });
        }};
        Response response = get("/users/v1/_debug", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void getAllUsersDebugMixValidAndInvalidUsers() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Object body = new HashMap<String, Object>() {{
            put("users", new Object[] { 
                new HashMap<String, Object>() {{
                    put("admin", false);
                    put("email", "fixture24\u0040example.invalid");
                    put("password", "pass1");
                    put("username", "name1");
                }}, 
                new HashMap<String, Object>() {{
                    put("admin", false);
                    put("email", "invalid-email");
                    put("password", "pass2");
                    put("username", "name2");
                }} 
            });
        }};
        Response response = get("/users/v1/_debug", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }
}