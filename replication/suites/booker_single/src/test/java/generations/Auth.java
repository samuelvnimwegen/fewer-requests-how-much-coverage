package generations;

import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import static config.RestfulBookerAPI.*;
import static io.restassured.RestAssured.given;

public class Auth {

    public Response authenticate(String username, String password) {
        String requestBody = String.format("{\"username\":\"%s\", \"password\":\"%s\"}", username, password);
        Response response = given()
                .header("Content-Type", "application/json")
                .body(requestBody)
                .when()
                .post(BASE_URL + "/auth");
        return response;
    }

    @Test
    public void authHappyPath() {
        String username = "validUser";
        String password = "validPassword";
        Response response = authenticate(username, password);
        
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getString("token"));
    }

    @Test
    public void authInvalidUsername() {
        String username = "invalidUser";
        String password = "validPassword";
        Response response = authenticate(username, password);
        
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.getBody().asString(), "invalid request");
    }

    @Test
    public void authInvalidPassword() {
        String username = "validUser";
        String password = "invalidPassword";
        Response response = authenticate(username, password);
        
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.getBody().asString(), "invalid request");
    }

    @Test
    public void authEmptyUsername() {
        String username = "";
        String password = "validPassword";
        Response response = authenticate(username, password);
        
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.getBody().asString(), "invalid request");
    }

    @Test
    public void authEmptyPassword() {
        String username = "validUser";
        String password = "";
        Response response = authenticate(username, password);
        
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.getBody().asString(), "invalid request");
    }

    @Test
    public void authBothEmpty() {
        String username = "";
        String password = "";
        Response response = authenticate(username, password);
        
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.getBody().asString(), "invalid request");
    }

    @Test
    public void authSpecialCharactersInUsername() {
        String username = "!@#$%^&*()";
        String password = "validPassword";
        Response response = authenticate(username, password);
        
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.getBody().asString(), "invalid request");
    }

    @Test
    public void authSpecialCharactersInPassword() {
        String username = "validUser";
        String password = "!@#$%^&*()";
        Response response = authenticate(username, password);
        
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.getBody().asString(), "invalid request");
    }

    @Test
    public void authLongUsername() {
        String username = "a".repeat(256); // Assuming max length is 255
        String password = "validPassword";
        Response response = authenticate(username, password);
        
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.getBody().asString(), "invalid request");
    }

    @Test
    public void authLongPassword() {
        String username = "validUser";
        String password = "a".repeat(256); // Assuming max length is 255
        Response response = authenticate(username, password);
        
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.getBody().asString(), "invalid request");
    }
}