package generations.single_agent;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import java.util.List;
import java.util.Map;

public class Usercreatewitharray extends RestAssuredClient {

    @Test
    public void createUserWithSingleValidUser() {
        String userJson = "[{\"id\": 1, \"username\": \"testuser\", \"firstName\": \"Test\", \"lastName\": \"User\", \"email\": \"fixture5\u0040example.invalid\", \"password\": \"password\", \"phone\": \"1234567890\", \"userStatus\": 1}]";
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = post("/user/createWithArray", null, headers, userJson);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserWithMultipleValidUsers() {
        String usersJson = "[{\"id\": 1, \"username\": \"user1\", \"firstName\": \"First\", \"lastName\": \"User\", \"email\": \"fixture6\u0040example.invalid\", \"password\": \"password1\", \"phone\": \"1234567890\", \"userStatus\": 1}," +
                           "{\"id\": 2, \"username\": \"user2\", \"firstName\": \"Second\", \"lastName\": \"User\", \"email\": \"fixture7\u0040example.invalid\", \"password\": \"password2\", \"phone\": \"0987654321\", \"userStatus\": 2}]";
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = post("/user/createWithArray", null, headers, usersJson);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserWithEmptyArray() {
        String emptyArrayJson = "[]";
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = post("/user/createWithArray", null, headers, emptyArrayJson);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserWithNullBody() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = post("/user/createWithArray", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void createUserWithInvalidUserObject() {
        String invalidUserJson = "[{\"id\": \"invalid\", \"username\": 123, \"firstName\": null, \"lastName\": \"\", \"email\": \"invalidemail\", \"password\": \"\", \"phone\": \"\", \"userStatus\": \"invalid\"}]";
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = post("/user/createWithArray", null, headers, invalidUserJson);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void createUserWithMaxFieldLengths() {
        String maxFieldUserJson = "[{\"id\": 1, \"username\": \"" + "a".repeat(255) + "\", \"firstName\": \"" + "b".repeat(255) + "\", \"lastName\": \"" + "c".repeat(255) + "\", \"email\": \"" + "d".repeat(255) + "@example.invalid\", \"password\": \"" + "e".repeat(255) + "\", \"phone\": \"" + "1".repeat(20) + "\", \"userStatus\": 1}]";
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = post("/user/createWithArray", null, headers, maxFieldUserJson);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserWithSpecialCharacters() {
        String specialCharUserJson = "[{\"id\": 1, \"username\": \"!@#$%^&*()_+\", \"firstName\": \"<>?\":{}|\", \"lastName\": \"[];',./\", \"email\": \"fixture8\u0040example.invalid\", \"password\": \"pass!@#$\", \"phone\": \"123-456-7890\", \"userStatus\": 1}]";
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = post("/user/createWithArray", null, headers, specialCharUserJson);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserWithUnsupportedContentType() {
        String userJson = "[{\"id\": 1, \"username\": \"testuser\", \"firstName\": \"Test\", \"lastName\": \"User\", \"email\": \"fixture5\u0040example.invalid\", \"password\": \"password\", \"phone\": \"1234567890\", \"userStatus\": 1}]";
        Map<String, Object> headers = Map.of("Content-Type", "text/plain");
        Response response = post("/user/createWithArray", null, headers, userJson);
        Assert.assertEquals(response.getStatusCode(), 415);
    }

    @Test
    public void createUserResponseAsJson() {
        String userJson = "[{\"id\": 1, \"username\": \"testuser\", \"firstName\": \"Test\", \"lastName\": \"User\", \"email\": \"fixture5\u0040example.invalid\", \"password\": \"password\", \"phone\": \"1234567890\", \"userStatus\": 1}]";
        Map<String, Object> headers = Map.of("Content-Type", "application/json", "Accept", "application/json");
        Response response = post("/user/createWithArray", null, headers, userJson);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getContentType().contains("application/json"));
    }

    @Test
    public void createUserResponseAsXml() {
        String userJson = "[{\"id\": 1, \"username\": \"testuser\", \"firstName\": \"Test\", \"lastName\": \"User\", \"email\": \"fixture5\u0040example.invalid\", \"password\": \"password\", \"phone\": \"1234567890\", \"userStatus\": 1}]";
        Map<String, Object> headers = Map.of("Content-Type", "application/json", "Accept", "application/xml");
        Response response = post("/user/createWithArray", null, headers, userJson);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getContentType().contains("application/xml"));
    }
}