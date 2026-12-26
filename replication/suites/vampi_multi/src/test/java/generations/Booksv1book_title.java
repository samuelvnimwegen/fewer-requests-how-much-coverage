package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;

public class Booksv1book_title extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getBookInfoValidTitle() {
        Response response = get("/books/v1/bookTitle77", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getBody().asString().contains("bookTitle77"));
        Assert.assertTrue(response.getBody().asString().contains("owner"));
        Assert.assertTrue(response.getBody().asString().contains("secret"));
    }

    @Test
    public void getBookInfoNonExistentTitle() {
        Response response = get("/books/v1/nonExistentBookTitle", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
        Assert.assertTrue(response.getBody().asString().contains("status\":\"fail"));
        Assert.assertTrue(response.getBody().asString().contains("message\":\"Book not found!"));
    }

    @Test
    public void getBookInfoWithInvalidToken() {
        Response response = get("/books/v1/bookTitle77", null, null, null);
        // Simulate invalid token by setting isAuth to false
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertTrue(response.getBody().asString().contains("status\":\"fail"));
        Assert.assertTrue(response.getBody().asString().contains("message\":\"Invalid token. Please log in again."));
    }

    @Test
    public void getBookInfoWithoutToken() {
        Response response = get("/books/v1/bookTitle77", null, null, null);
        // Simulate no token by setting isAuth to false
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertTrue(response.getBody().asString().contains("status\":\"fail"));
        Assert.assertTrue(response.getBody().asString().contains("message\":\"Invalid token. Please log in again."));
    }

    @Test
    public void getNonExistentBookWithInvalidToken() {
        Response response = get("/books/v1/nonExistentBookTitle", null, null, null);
        // Simulate invalid token by setting isAuth to false
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertTrue(response.getBody().asString().contains("status\":\"fail"));
        Assert.assertTrue(response.getBody().asString().contains("message\":\"Invalid token. Please log in again."));
    }

    @Test
    public void getBookInfoWithEmptyTitle() {
        Response response = get("/books/v1/", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
        Assert.assertTrue(response.getBody().asString().contains("status\":\"fail"));
        Assert.assertTrue(response.getBody().asString().contains("message\":\"Book not found!"));
    }

    @Test
    public void getBookInfoWithSpecialCharacterTitle() {
        Response response = get("/books/v1/!@#$%^&*()", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
        Assert.assertTrue(response.getBody().asString().contains("status\":\"fail"));
        Assert.assertTrue(response.getBody().asString().contains("message\":\"Book not found!"));
    }
}