package generations.single_agent;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import java.util.Map;

public class Userlogin extends RestAssuredClient {

    @Test
    public void loginUserWithValidCredentials() {
        Map<String, Object> params = Map.of("username", "validUser", "password", "validPassword");
        Response response = get("/user/login", params, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.getHeader("X-Expires-After"));
        Assert.assertNotNull(response.getHeader("X-Rate-Limit"));
        Assert.assertTrue(response.getBody().asString().contains("logged in user session"));
    }

    @Test
    public void loginUserWithInvalidUsername() {
        Map<String, Object> params = Map.of("username", "invalidUser", "password", "validPassword");
        Response response = get("/user/login", params, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void loginUserWithInvalidPassword() {
        Map<String, Object> params = Map.of("username", "validUser", "password", "invalidPassword");
        Response response = get("/user/login", params, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void loginUserWithEmptyUsername() {
        Map<String, Object> params = Map.of("username", "", "password", "validPassword");
        Response response = get("/user/login", params, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void loginUserWithEmptyPassword() {
        Map<String, Object> params = Map.of("username", "validUser", "password", "");
        Response response = get("/user/login", params, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void loginUserWithEmptyCredentials() {
        Map<String, Object> params = Map.of("username", "", "password", "");
        Response response = get("/user/login", params, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void loginUserWithSpecialCharactersInUsername() {
        Map<String, Object> params = Map.of("username", "user!@#", "password", "validPassword");
        Response response = get("/user/login", params, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void loginUserWithSpecialCharactersInPassword() {
        Map<String, Object> params = Map.of("username", "validUser", "password", "pass!@#");
        Response response = get("/user/login", params, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void loginUserWithLongUsername() {
        String longUsername = "user".repeat(50);
        Map<String, Object> params = Map.of("username", longUsername, "password", "validPassword");
        Response response = get("/user/login", params, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void loginUserWithLongPassword() {
        String longPassword = "pass".repeat(50);
        Map<String, Object> params = Map.of("username", "validUser", "password", longPassword);
        Response response = get("/user/login", params, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }
}