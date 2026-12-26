package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;
import java.util.HashMap;
import java.util.Map;

public class Usersv1login extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void loginSuccess() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        headers.put("Accept", "application/json");
        Map<String, Object> params = new HashMap<>();
        params.put("username", "name1");
        params.put("password", "pass1");
        Response response = post("/users/v1/login", params, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getBody().asString().contains("auth_token"));
        Assert.assertTrue(response.getBody().asString().contains("Successfully logged in."));
        Assert.assertTrue(response.getBody().asString().contains("success"));
    }

    @Test
    public void loginFailureIncorrectPassword() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        headers.put("Accept", "application/json");
        Map<String, Object> params = new HashMap<>();
        params.put("username", "name1");
        params.put("password", "wrongpass");
        Response response = post("/users/v1/login", params, headers, null);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertTrue(response.getBody().asString().contains("Password is not correct for the given username."));
    }

    @Test
    public void loginFailureInvalidUsername() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        headers.put("Accept", "application/json");
        Map<String, Object> params = new HashMap<>();
        params.put("username", "invalidUser");
        params.put("password", "pass1");
        Response response = post("/users/v1/login", params, headers, null);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertTrue(response.getBody().asString().contains("Password is not correct for the given username."));
    }

    @Test
    public void loginFailureInvalidUsernameAndPassword() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        headers.put("Accept", "application/json");
        Map<String, Object> params = new HashMap<>();
        params.put("username", "invalidUser");
        params.put("password", "wrongPass");
        Response response = post("/users/v1/login", params, headers, null);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertTrue(response.getBody().asString().contains("Password is not correct for the given username."));
    }

    @Test
    public void loginFailureMissingUsername() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        headers.put("Accept", "application/json");
        Map<String, Object> params = new HashMap<>();
        params.put("password", "pass1");
        Response response = post("/users/v1/login", params, headers, null);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertTrue(response.getBody().asString().contains("Username is required."));
    }

    @Test
    public void loginFailureMissingPassword() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        headers.put("Accept", "application/json");
        Map<String, Object> params = new HashMap<>();
        params.put("username", "name1");
        Response response = post("/users/v1/login", params, headers, null);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertTrue(response.getBody().asString().contains("Password is required."));
    }

    @Test
    public void loginFailureEmptyUsernameAndPassword() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        headers.put("Accept", "application/json");
        Map<String, Object> params = new HashMap<>();
        params.put("username", "");
        params.put("password", "");
        Response response = post("/users/v1/login", params, headers, null);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertTrue(response.getBody().asString().contains("Username and password cannot be empty."));
    }
}