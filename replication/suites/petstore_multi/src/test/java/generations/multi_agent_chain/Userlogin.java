package generations.multi_agent_chain;

import client.RestAssuredClient;
import io.restassured.http.ContentType;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;
import java.util.Map;


public class Userlogin extends RestAssuredClient {

    private Map<String, Object> getHeaders() {
        return Map.of(
            "Content-Type", "application/json",
            "Accept", "application/json",
            "X-Requested-With", "XMLHttpRequest"
        );
    }

    @Test
    public void loginSuccess() {
        Map<String, Object> params = Map.of(
            "username", "validUser",
            "password", "validPassword"
        );
        Response response = post("/user/login", params, getHeaders(), null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getString("token"));
    }

    @Test
    public void loginFailureInvalidUsername() {
        Map<String, Object> params = Map.of(
            "username", "invalidUser",
            "password", "validPassword"
        );
        Response response = post("/user/login", params, getHeaders(), null);
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertEquals(response.jsonPath().getString("message"), "Invalid credentials");
    }

    @Test
    public void loginFailureInvalidPassword() {
        Map<String, Object> params = Map.of(
            "username", "validUser",
            "password", "invalidPassword"
        );
        Response response = post("/user/login", params, getHeaders(), null);
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertEquals(response.jsonPath().getString("message"), "Invalid credentials");
    }

    @Test
    public void loginFailureInvalidCredentials() {
        Map<String, Object> params = Map.of(
            "username", "invalidUser",
            "password", "invalidPassword"
        );
        Response response = post("/user/login", params, getHeaders(), null);
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertEquals(response.jsonPath().getString("message"), "Invalid credentials");
    }

    @Test
    public void loginFailureMissingUsername() {
        Map<String, Object> params = Map.of(
            "username", "",
            "password", "validPassword"
        );
        Response response = post("/user/login", params, getHeaders(), null);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.jsonPath().getString("message"), "Username is required");
    }

    @Test
    public void loginFailureMissingPassword() {
        Map<String, Object> params = Map.of(
            "username", "validUser",
            "password", ""
        );
        Response response = post("/user/login", params, getHeaders(), null);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.jsonPath().getString("message"), "Password is required");
    }

    @Test
    public void loginFailureBothMissing() {
        Map<String, Object> params = Map.of(
            "username", "",
            "password", ""
        );
        Response response = post("/user/login", params, getHeaders(), null);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.jsonPath().getString("message"), "Both username and password are required");
    }

    @Test
    public void loginResponseTypeSuccess() {
        Map<String, Object> params = Map.of(
            "username", "validUser",
            "password", "validPassword"
        );
        Response response = post("/user/login", params, getHeaders(), null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getContentType().contains("application/json"));
    }

    @Test
    public void loginResponseTypeFailure() {
        Map<String, Object> params = Map.of(
            "username", "invalidUser",
            "password", "invalidPassword"
        );
        Response response = post("/user/login", params, getHeaders(), null);
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertTrue(response.getContentType().contains("application/json"));
    }

    @Test
    public void loginResponseTypeBadRequest() {
        Map<String, Object> params = Map.of(
            "username", "",
            "password", ""
        );
        Response response = post("/user/login", params, getHeaders(), null);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertTrue(response.getContentType().contains("application/json"));
    }
}